package telephony

import (
	"context"
	"encoding/json"
	"io"
	"net/http"
	"sort"
	"strings"
	"time"
)

type Check struct {
	State        string                    `json:"state"`
	Conversation string                    `json:"conversation,omitempty"`
	ARI          string                    `json:"ari,omitempty"`
	Media        string                    `json:"media,omitempty"`
	Live         bool                      `json:"live"`
	Components   map[string]VoiceComponent `json:"voice_components,omitempty"`
	BargeIn      *bool                     `json:"barge_in_enabled,omitempty"`
}

type Endpoint struct {
	Extension string `json:"extension"`
	State     string `json:"state"`
}

func Endpoints(ctx context.Context, address, password string) []Endpoint {
	result := []Endpoint{}
	if address == "" || password == "" {
		return result
	}
	base, ok := strings.CutSuffix(address, "/asterisk/info")
	if !ok {
		return result
	}
	status, body := get(ctx, base+"/endpoints/PJSIP", "callcenter", password)
	if status != http.StatusOK {
		return result
	}
	var endpoints []struct {
		Resource string `json:"resource"`
		State    string `json:"state"`
	}
	if json.Unmarshal(body, &endpoints) != nil {
		return result
	}
	for _, e := range endpoints {
		if IsHumanExtension(e.Resource) || IsDemoExtension(e.Resource) {
			result = append(result, Endpoint{e.Resource, e.State})
		}
	}
	sort.Slice(result, func(i, j int) bool { return result[i].Extension < result[j].Extension })
	return result
}

type VoiceComponent struct {
	Configured bool   `json:"configured"`
	Model      string `json:"model"`
}

var statusClient = &http.Client{
	Timeout:       2 * time.Second,
	CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
}

func get(ctx context.Context, url, user, password string) (int, []byte) {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, url, nil)
	if err != nil {
		return 0, nil
	}
	if user != "" {
		req.SetBasicAuth(user, password)
	}
	res, err := statusClient.Do(req)
	if err != nil {
		return 0, nil
	}
	defer res.Body.Close()
	data, _ := io.ReadAll(io.LimitReader(res.Body, 32<<10))
	return res.StatusCode, data
}

func Asterisk(ctx context.Context, url, password string) Check {
	if url == "" || password == "" {
		return Check{State: "NOT_CONFIGURED"}
	}
	code, _ := get(ctx, url, "callcenter", password)
	switch code {
	case 200:
		return Check{State: "HEALTHY", Live: true}
	case 401, 403:
		return Check{State: "AUTH_FAILED"}
	default:
		return Check{State: "UNAVAILABLE"}
	}
}

func AVA(ctx context.Context, base string) Check {
	if base == "" {
		return Check{State: "DISABLED"}
	}
	code, body := get(ctx, base+"/health", "", "")
	live, _ := get(ctx, base+"/live", "", "")
	if code == 0 {
		return Check{State: "UNAVAILABLE", Live: live == http.StatusOK}
	}
	var health struct {
		Status      string                    `json:"status"`
		ARI         bool                      `json:"ari_connected"`
		Components  map[string]VoiceComponent `json:"voice_components"`
		BargeIn     *bool                     `json:"barge_in_enabled"`
		AudioSocket struct {
			Listening bool `json:"listening"`
		} `json:"audiosocket"`
	}
	result := Check{State: "DEGRADED", Conversation: "NOT_READY", ARI: "UNAVAILABLE", Media: "UNAVAILABLE", Live: live == http.StatusOK}
	if json.Unmarshal(body, &health) != nil {
		return result
	}
	if health.ARI {
		result.ARI = "CONNECTED"
	}
	result.Components = health.Components
	result.BargeIn = health.BargeIn
	if health.AudioSocket.Listening {
		result.Media = "LISTENING"
	}
	if health.ARI && health.AudioSocket.Listening && code == http.StatusOK {
		result.State = "HEALTHY"
	}
	if health.Status == "healthy" {
		if ready, _ := get(ctx, base+"/ready", "", ""); ready == http.StatusOK {
			result.Conversation = "READY"
		}
	}
	return result
}
