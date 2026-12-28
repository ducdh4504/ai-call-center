package demo

import (
	"context"
	"encoding/json"
	"io"
	"net/http"
	"strings"
	"testing"
	"time"
)

type responseStub func(*http.Request) *http.Response

func (f responseStub) RoundTrip(r *http.Request) (*http.Response, error) { return f(r), nil }

func TestProviderChatKeepsOnlyFinalContent(t *testing.T) {
	const key = "mock-test-key"
	p, err := NewProviders(ProviderConfig{LLMBase: "http://provider.test", LLMPath: "/v1/chat/completions", LLMModel: "ornith-test", Key: key, Timeout: time.Second})
	if err != nil {
		t.Fatal(err)
	}
	for _, test := range []struct {
		name, content, finish string
		valid                 bool
	}{
		{"final content", "Xin chào", "stop", true},
		{"hidden block", "<think>secret</think>Xin chào", "stop", false},
		{"truncated", "Xin", "length", false},
		{"credential", key, "stop", false},
	} {
		t.Run(test.name, func(t *testing.T) {
			p.http.Transport = responseStub(func(req *http.Request) *http.Response {
				if req.URL.Path != "/v1/chat/completions" || req.Header.Get("Authorization") != "Bearer "+key {
					t.Error("unexpected configured endpoint or authentication")
				}
				data, _ := json.Marshal(map[string]any{"choices": []map[string]any{
					{"finish_reason": test.finish, "message": map[string]string{"content": test.content, "reasoning_content": "private deliberation"}},
				}})
				return &http.Response{StatusCode: http.StatusOK, Body: io.NopCloser(strings.NewReader(string(data)))}
			})
			answer, status, err := p.Chat(context.Background(), "Xin chào")
			if status != http.StatusOK || (err == nil) != test.valid || test.valid && answer != test.content || !test.valid && answer != "" {
				t.Fatalf("answer=%q status=%d err=%v", answer, status, err)
			}
		})
	}
}

func TestTTSRejectsInvalidWAVAndSendsCustomerVoice(t *testing.T) {
	p, err := NewProviders(ProviderConfig{TTSBase: "http://provider.test", TTSPath: "/v1/audio/speech", TTSModel: "vienue-test", Key: "mock-test-key", Timeout: time.Second})
	if err != nil {
		t.Fatal(err)
	}
	p.http.Transport = responseStub(func(req *http.Request) *http.Response {
		var input map[string]string
		if err := json.NewDecoder(req.Body).Decode(&input); err != nil || input["model"] != "vienue-test" || input["response_format"] != "wav" ||
			input["input"] != "Xin chào" || input["voice"] != "Minh Quân" || len(input) != 4 {
			t.Errorf("unexpected GPUStack request: %v", input)
		}
		return &http.Response{StatusCode: http.StatusOK, Header: http.Header{"Content-Type": {"audio/wav"}},
			Body: io.NopCloser(strings.NewReader("not audio"))}
	})
	speech, err := p.Speak(context.Background(), "Xin chào", p.config.VoiceDefaults.Customer)
	if err == nil || speech.Status != http.StatusOK || len(speech.PCMU) != 0 {
		t.Fatalf("malformed WAV was accepted: %d %v", speech.Status, err)
	}
}

func TestPreviewUsesNativeSpeedOnlyForConsultant(t *testing.T) {
	p, err := NewProviders(ProviderConfig{TTSBase: "http://provider.test", TTSPath: "/v1/audio/speech",
		TTSModel: "vienue-test", Key: "mock-test-key", Timeout: time.Second})
	if err != nil {
		t.Fatal(err)
	}
	for _, customer := range []bool{false, true} {
		p.http.Transport = responseStub(func(req *http.Request) *http.Response {
			var input map[string]any
			if err := json.NewDecoder(req.Body).Decode(&input); err != nil {
				t.Error(err)
			}
			speed, present := input["speed"]
			if input["voice"] != "Mai Anh" || customer && present || !customer && speed != 1.10 {
				t.Errorf("unexpected preview request for customer=%t: %v", customer, input)
			}
			return &http.Response{StatusCode: http.StatusServiceUnavailable, Body: io.NopCloser(strings.NewReader(""))}
		})
		if _, err := p.Preview(context.Background(), "Mai Anh", customer); err == nil {
			t.Fatal("provider error was ignored")
		}
	}
}
