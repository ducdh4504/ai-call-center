package stt

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"mime/multipart"
	"net/http"
	"net/textproto"
	"net/url"
	"os"
	"strings"
	"time"
	"unicode"
)

type TranscriptionResult struct{ Text string }

type Provider interface {
	Transcribe(context.Context, string) (TranscriptionResult, error)
}

type GPUStack struct {
	endpoint, model, key string
	client               *http.Client
}

func NewGPUStack(base, path, model, key string, timeout time.Duration) (*GPUStack, error) {
	endpoint, err := url.Parse(base)
	if err != nil || endpoint.Hostname() == "" || endpoint.User != nil ||
		(endpoint.Scheme != "http" && endpoint.Scheme != "https") || endpoint.RawQuery != "" || endpoint.Fragment != "" {
		return nil, errors.New("STT_BASE_URL must be an HTTP(S) URL without credentials, query or fragment")
	}
	resource, err := url.Parse(path)
	if err != nil || !strings.HasPrefix(path, "/") || strings.HasPrefix(path, "//") ||
		resource.Host != "" || resource.IsAbs() || resource.RawQuery != "" || resource.Fragment != "" {
		return nil, errors.New("STT_TRANSCRIBE_PATH must be an absolute URL path")
	}
	endpoint.Path = strings.TrimRight(endpoint.Path, "/") + resource.Path
	endpoint.RawPath = ""
	if strings.ContainsAny(key, "\r\n") {
		return nil, errors.New("STT_API_KEY contains a line break")
	}
	return &GPUStack{endpoint.String(), model, key, &http.Client{
		Timeout:       timeout,
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
	}}, nil
}

func (p *GPUStack) Transcribe(ctx context.Context, path string) (TranscriptionResult, error) {
	file, err := os.Open(path)
	if err != nil {
		return TranscriptionResult{}, err
	}
	defer file.Close()
	var body bytes.Buffer
	form := multipart.NewWriter(&body)
	if err = form.WriteField("model", p.model); err != nil {
		return TranscriptionResult{}, err
	}
	header := textproto.MIMEHeader{
		"Content-Disposition": {`form-data; name="file"; filename="audio.wav"`},
		"Content-Type":        {"audio/wav"},
	}
	part, err := form.CreatePart(header)
	if err != nil {
		return TranscriptionResult{}, err
	}
	count, err := io.Copy(part, io.LimitReader(file, 10<<20))
	if err != nil {
		return TranscriptionResult{}, err
	}
	if count == 10<<20 {
		return TranscriptionResult{}, errors.New("normalized audio exceeds the request size limit")
	}
	if err = form.Close(); err != nil {
		return TranscriptionResult{}, err
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, p.endpoint, &body)
	if err != nil {
		return TranscriptionResult{}, errors.New("could not create GPUStack request")
	}
	req.Header.Set("Content-Type", form.FormDataContentType())
	req.Header.Set("Authorization", "Bearer "+p.key)
	req.Header.Set("Accept", "application/json")
	res, err := p.client.Do(req)
	if err != nil {
		var failure *url.Error
		if errors.As(err, &failure) {
			err = failure.Err
		}
		return TranscriptionResult{}, fmt.Errorf("GPUStack request failed: %s", p.safe(err.Error()))
	}
	defer res.Body.Close()
	data, err := io.ReadAll(io.LimitReader(res.Body, (1<<20)+1))
	if err != nil {
		return TranscriptionResult{}, fmt.Errorf("GPUStack response read failed: %s", p.safe(err.Error()))
	}
	if len(data) > 1<<20 {
		return TranscriptionResult{}, fmt.Errorf("GPUStack HTTP %d response exceeds 1 MiB", res.StatusCode)
	}
	if res.StatusCode < 200 || res.StatusCode >= 300 {
		var failure struct {
			Error struct {
				Message string `json:"message"`
			} `json:"error"`
		}
		detail := string(data)
		if json.Unmarshal(data, &failure) == nil && failure.Error.Message != "" {
			detail = failure.Error.Message
		}
		return TranscriptionResult{}, fmt.Errorf("GPUStack HTTP %d: %s", res.StatusCode, p.safe(detail))
	}
	var response struct {
		Text *string `json:"text"`
	}
	if json.Unmarshal(data, &response) != nil || response.Text == nil {
		return TranscriptionResult{}, errors.New("GPUStack returned an invalid response: expected JSON with a text string")
	}
	if p.key != "" && strings.Contains(*response.Text, p.key) {
		return TranscriptionResult{}, errors.New("GPUStack response contained a credential and was discarded")
	}
	return TranscriptionResult{Text: *response.Text}, nil
}

func (p *GPUStack) safe(s string) string {
	if p.key != "" {
		s = strings.ReplaceAll(s, p.key, "[redacted]")
	}
	s = strings.TrimSpace(strings.Map(func(r rune) rune {
		if unicode.IsControl(r) {
			return ' '
		}
		return r
	}, s))
	runes := []rune(s)
	if len(runes) > 600 {
		s = string(runes[:600]) + "…"
	}
	return s
}
