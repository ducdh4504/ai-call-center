package stt

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"mime/multipart"
	"net"
	"net/http"
	"net/textproto"
	"net/url"
	"os"
	"strconv"
	"strings"
	"syscall"
	"time"
	"unicode"
)

type TranscriptionResult struct {
	Text       string
	Timestamps json.RawMessage
	HTTPStatus int
}

type Provider interface {
	Transcribe(ctx context.Context, path, model, language string, duration float64) (TranscriptionResult, error)
}

type GPUStack struct {
	endpoint, key string
	client        *http.Client
}

func NewGPUStack(base, path, key string, timeout time.Duration) (*GPUStack, error) {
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
	return &GPUStack{endpoint.String(), key, &http.Client{
		Timeout:       timeout,
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
	}}, nil
}

func (p *GPUStack) Transcribe(ctx context.Context, path, model, language string, duration float64) (TranscriptionResult, error) {
	file, err := os.Open(path)
	if err != nil {
		return TranscriptionResult{}, errors.New("could not open segment audio")
	}
	defer file.Close()
	var body bytes.Buffer
	form := multipart.NewWriter(&body)
	if err = form.WriteField("model", model); err != nil {
		return TranscriptionResult{}, err
	}
	if language != "" {
		if err = form.WriteField("language", language); err != nil {
			return TranscriptionResult{}, err
		}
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
		return TranscriptionResult{}, &RequestError{Message: "GPUStack request failed: " + p.safe(err.Error()), Temporary: temporaryNetwork(err)}
	}
	defer res.Body.Close()
	data, err := io.ReadAll(io.LimitReader(res.Body, (1<<20)+1))
	if err != nil {
		return TranscriptionResult{}, &RequestError{Message: "GPUStack response read failed: " + p.safe(err.Error()), Temporary: temporaryNetwork(err)}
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
		transient := res.StatusCode == 429 || res.StatusCode == 500 || res.StatusCode == 502 ||
			res.StatusCode == 503 || res.StatusCode == 504
		return TranscriptionResult{}, &RequestError{Message: fmt.Sprintf("GPUStack HTTP %d: %s", res.StatusCode, p.safe(detail)),
			Temporary: transient, Status: res.StatusCode, RetryAfter: retryAfter(res.Header.Get("Retry-After"))}
	}
	var response struct {
		Text     *string         `json:"text"`
		Segments json.RawMessage `json:"segments"`
	}
	if json.Unmarshal(data, &response) != nil || response.Text == nil {
		return TranscriptionResult{}, errors.New("GPUStack returned an invalid response: expected JSON with a text string")
	}
	if p.key != "" && strings.Contains(*response.Text, p.key) {
		return TranscriptionResult{}, errors.New("GPUStack response contained a credential and was discarded")
	}
	return TranscriptionResult{Text: *response.Text, Timestamps: p.timestamps(response.Segments, duration), HTTPStatus: res.StatusCode}, nil
}

type RequestError struct {
	Message    string
	Temporary  bool
	Status     int
	RetryAfter time.Duration
}

func (e *RequestError) Error() string { return e.Message }

func temporaryNetwork(err error) bool {
	var failure net.Error
	return errors.As(err, &failure) && (failure.Timeout() || failure.Temporary()) ||
		errors.Is(err, syscall.ECONNREFUSED) || errors.Is(err, syscall.ECONNRESET) ||
		errors.Is(err, syscall.EPIPE) || errors.Is(err, io.ErrUnexpectedEOF) || errors.Is(err, io.EOF)
}

func retryAfter(value string) time.Duration {
	if seconds, err := strconv.ParseInt(value, 10, 32); err == nil && seconds >= 0 {
		return time.Duration(seconds) * time.Second
	}
	if date, err := http.ParseTime(value); err == nil {
		return max(time.Until(date), 0)
	}
	return 0
}

// Keep only validated provider-supplied offsets. They are relative to a chunk.
func (p *GPUStack) timestamps(raw json.RawMessage, duration float64) json.RawMessage {
	var segments []struct {
		Start *float64 `json:"start"`
		End   *float64 `json:"end"`
		Text  string   `json:"text,omitempty"`
	}
	if json.Unmarshal(raw, &segments) != nil || len(segments) == 0 || len(segments) > 4096 {
		return nil
	}
	last := 0.0
	for _, part := range segments {
		if part.Start == nil || part.End == nil || *part.Start < last || *part.End <= *part.Start || *part.End > duration ||
			(p.key != "" && strings.Contains(part.Text, p.key)) {
			return nil
		}
		last = *part.End
	}
	result, _ := json.Marshal(segments)
	return result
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
