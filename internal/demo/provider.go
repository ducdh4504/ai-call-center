package demo

import (
	"bytes"
	"context"
	"encoding/binary"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math"
	"net/http"
	"net/url"
	"os"
	"os/exec"
	"regexp"
	"strings"
	"sync"
	"time"

	"ai-call-center/internal/storage"
	"ai-call-center/internal/stt"
)

type ProviderConfig struct {
	STTBase, STTPath, Language string
	STTModels                  []string
	LLMBase, LLMPath, LLMModel string
	TTSBase, TTSPath, TTSModel string
	VoiceDefaults              storage.VoiceProfiles
	ConsultantSpeechRate       float64
	Key                        string
	Timeout                    time.Duration
}
type Providers struct {
	config    ProviderConfig
	http      *http.Client
	stt       *stt.GPUStack
	endpoints map[string]string
	reachMu   sync.Mutex
	checks    map[string]reachResult
}
type reachResult struct {
	at        time.Time
	reachable bool
}

type Health struct {
	Role         string `json:"role"`
	Model        string `json:"model"`
	Configured   bool   `json:"configured"`
	Reachability string `json:"reachability"`
	CheckedAt    int64  `json:"checked_at_ms,omitempty"`
	State        string `json:"state"`
}

func NewProviders(c ProviderConfig) (*Providers, error) {
	if c.ConsultantSpeechRate == 0 {
		c.ConsultantSpeechRate = 1.10
	}
	if math.IsNaN(c.ConsultantSpeechRate) || c.ConsultantSpeechRate < 0.5 || c.ConsultantSpeechRate > 2 {
		return nil, errors.New("TTS_SPEECH_RATE must be between 0.5 and 2.0")
	}
	if c.VoiceDefaults.Consultant == "" {
		c.VoiceDefaults.Consultant = "Mai Anh"
	}
	if c.VoiceDefaults.Customer == "" {
		c.VoiceDefaults.Customer = "Minh Quân"
	}
	if err := ValidateProfiles(c.VoiceDefaults); err != nil {
		return nil, fmt.Errorf("invalid TTS_VOICE or DEMO_CALLER_VOICE: %w", err)
	}
	p := &Providers{config: c, http: &http.Client{Timeout: c.Timeout, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }},
		endpoints: map[string]string{}, checks: map[string]reachResult{}}
	for role, base := range map[string]string{"stt": c.STTBase, "llm": c.LLMBase, "tts": c.TTSBase} {
		if base == "" {
			continue
		}
		path := map[string]string{"stt": c.STTPath, "llm": c.LLMPath, "tts": c.TTSPath}[role]
		value, err := providerURL(base, path)
		if err != nil {
			return nil, fmt.Errorf("invalid %s provider URL configuration", role)
		}
		p.endpoints[role] = value
	}
	if c.STTBase != "" && c.Key != "" {
		var err error
		p.stt, err = stt.NewGPUStack(c.STTBase, c.STTPath, c.Key, c.Timeout)
		if err != nil {
			return nil, err
		}
	}
	return p, nil
}
func providerURL(base, path string) (string, error) {
	u, err := url.Parse(base)
	if err != nil || u.Hostname() == "" || u.User != nil || u.RawQuery != "" || u.Fragment != "" || (u.Scheme != "http" && u.Scheme != "https") {
		return "", errors.New("invalid provider base")
	}
	resource, err := url.Parse(path)
	if err != nil || !strings.HasPrefix(path, "/") || strings.HasPrefix(path, "//") || resource.IsAbs() ||
		resource.Host != "" || resource.RawQuery != "" || resource.Fragment != "" {
		return "", errors.New("invalid inference path")
	}
	u.Path = strings.TrimRight(u.Path, "/") + resource.Path
	u.RawPath = ""
	return u.String(), nil
}

func (p *Providers) Models() []Health {
	items := []Health{}
	for _, role := range []string{"stt", "llm", "tts"} {
		models := p.config.STTModels
		if role == "llm" {
			models = []string{p.config.LLMModel}
		}
		if role == "tts" {
			models = []string{p.config.TTSModel}
		}
		for _, model := range models {
			h := Health{Role: role, Model: model, Configured: model != "" && p.config.Key != "" && p.endpoints[role] != "",
				Reachability: "UNKNOWN", State: "NOT_CONFIGURED"}
			if h.Configured {
				h.State = "CONFIGURED"
			}
			items = append(items, h)
		}
	}
	return items
}

func (p *Providers) Reach(ctx context.Context, h Health, probe bool) Health {
	if !h.Configured {
		return h
	}
	base := map[string]string{"stt": p.config.STTBase, "llm": p.config.LLMBase, "tts": p.config.TTSBase}[h.Role]
	p.reachMu.Lock()
	defer p.reachMu.Unlock()
	current, exists := p.checks[base]
	if probe && (!exists || time.Since(current.at) >= time.Minute) {
		target, _ := providerURL(base, "/v1/models")
		check, cancel := context.WithTimeout(ctx, 2*time.Second)
		req, err := http.NewRequestWithContext(check, http.MethodHead, target, nil)
		if err == nil {
			req.Header.Set("Authorization", "Bearer "+p.config.Key)
			res, err := p.http.Do(req)
			if err == nil {
				res.Body.Close()
				// Any HTTP response proves transport reachability, not model access.
				current.reachable = true
			} else {
				current.reachable = false
			}
		}
		cancel()
		current.at = time.Now()
		p.checks[base] = current
		exists = true
	}
	if exists && time.Since(current.at) < 5*time.Minute {
		h.CheckedAt = current.at.UnixMilli()
		if current.reachable {
			h.Reachability = "REACHABLE"
			h.State = "REACHABLE"
		} else {
			h.Reachability = "UNREACHABLE"
			h.State = "DEGRADED"
		}
	}
	return h
}

type providerError struct {
	Status int
	Detail string
}

func (e *providerError) Error() string { return e.Detail }

func (p *Providers) post(ctx context.Context, role string, body any) (data []byte, media string, status int, err error) {
	if p.endpoints[role] == "" || p.config.Key == "" {
		return nil, "", 0, errors.New("provider is not configured")
	}
	payload, err := json.Marshal(body)
	if err != nil {
		return nil, "", 0, err
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, p.endpoints[role], bytes.NewReader(payload))
	if err != nil {
		return nil, "", 0, errors.New("could not create provider request")
	}
	req.Header.Set("Authorization", "Bearer "+p.config.Key)
	req.Header.Set("Content-Type", "application/json")
	res, err := p.http.Do(req)
	if err != nil {
		if errors.Is(err, context.DeadlineExceeded) {
			return nil, "", 0, errors.New("provider request timed out")
		}
		if ctx.Err() != nil {
			return nil, "", 0, ctx.Err()
		}
		return nil, "", 0, errors.New("provider transport failed")
	}
	defer res.Body.Close()
	if res.StatusCode < 200 || res.StatusCode >= 300 {
		if role == "tts" && res.StatusCode == http.StatusBadRequest {
			var result struct {
				Error struct{ Code, Param string }
			}
			if json.NewDecoder(io.LimitReader(res.Body, 4096)).Decode(&result) == nil &&
				result.Error.Code == "invalid_voice" && result.Error.Param == "voice" {
				return nil, "", res.StatusCode, &providerError{res.StatusCode, "GPUStack rejected the selected voice preset (HTTP 400)"}
			}
		}
		return nil, "", res.StatusCode, &providerError{res.StatusCode, fmt.Sprintf("GPUStack returned HTTP %d", res.StatusCode)}
	}
	data, err = io.ReadAll(io.LimitReader(res.Body, (2<<20)+1))
	if err != nil || len(data) == 0 || len(data) > 2<<20 {
		return nil, "", res.StatusCode, errors.New("invalid or oversized provider response")
	}
	return data, strings.TrimSpace(strings.Split(res.Header.Get("Content-Type"), ";")[0]), res.StatusCode, nil
}

type Speech struct {
	WAV                  []byte
	Duration             float64
	Rate, Channels       int
	Status               int
	RequestMS, ConvertMS float64
	PCMU                 []byte
}

func (p *Providers) synthesize(ctx context.Context, text, voice string, rate float64) (Speech, error) {
	if !ValidVoice(voice) {
		return Speech{}, errors.New("select a supported GPUStack voice")
	}
	start := time.Now()
	body := map[string]any{"model": p.config.TTSModel, "voice": voice, "response_format": "wav", "input": text}
	if rate != 0 {
		body["speed"] = rate
	}
	data, media, status, err := p.post(ctx, "tts", body)
	s := Speech{Status: status, RequestMS: milliseconds(start)}
	if err != nil {
		return s, err
	}
	if media != "audio/wav" && media != "audio/x-wav" && media != "audio/wave" && media != "audio/vnd.wave" && media != "application/octet-stream" {
		return s, errors.New("GPUStack returned an unsupported audio MIME type")
	}
	frames, sampleRate, channels, err := wavInfo(data)
	if err != nil {
		return s, err
	}
	s.WAV, s.Rate, s.Channels = data, sampleRate, channels
	s.Duration = float64(frames) / float64(sampleRate)
	if s.Duration <= 0 || s.Duration > 24 {
		return s, errors.New("synthetic speech exceeded the 24-second audio limit")
	}
	return s, nil
}

func (p *Providers) Speak(ctx context.Context, text, voice string) (Speech, error) {
	return p.speak(ctx, text, voice, 0)
}

func (p *Providers) SpeakConsultant(ctx context.Context, text, voice string) (Speech, error) {
	return p.speak(ctx, text, voice, p.config.ConsultantSpeechRate)
}

func (p *Providers) speak(ctx context.Context, text, voice string, rate float64) (Speech, error) {
	s, err := p.synthesize(ctx, text, voice, rate)
	if err != nil {
		return s, err
	}
	start := time.Now()
	conv, cancel := context.WithTimeout(ctx, 5*time.Second)
	defer cancel()
	cmd := exec.CommandContext(conv, "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-xerror", "-protocol_whitelist", "pipe",
		"-f", "wav", "-i", "pipe:0", "-map", "0:a:0", "-ac", "1", "-ar", "8000", "-f", "mulaw", "pipe:1")
	cmd.Stdin = bytes.NewReader(s.WAV)
	s.PCMU, err = cmd.Output()
	s.ConvertMS = milliseconds(start)
	if err != nil || len(s.PCMU) < 80 || len(s.PCMU) > 24*8000 {
		return s, errors.New("synthetic speech could not be converted to valid PCMU")
	}
	nonzero := false
	for _, sample := range s.PCMU {
		if sample != 0xff && sample != 0x7f {
			nonzero = true
			break
		}
	}
	if !nonzero {
		return s, errors.New("provider speech audio was silent")
	}
	return s, nil
}

func wavInfo(data []byte) (int, int, int, error) {
	if len(data) < 44 || string(data[:4]) != "RIFF" || string(data[8:12]) != "WAVE" {
		return 0, 0, 0, errors.New("invalid WAV container")
	}
	var rate, channels, width, bytesOfPCM int
	for offset := 12; offset+8 <= len(data); {
		size := int(binary.LittleEndian.Uint32(data[offset+4:]))
		if size > len(data)-offset-8 {
			return 0, 0, 0, errors.New("truncated WAV chunk")
		}
		switch string(data[offset : offset+4]) {
		case "fmt ":
			part := data[offset+8 : offset+8+size]
			if len(part) < 16 || binary.LittleEndian.Uint16(part) != 1 {
				return 0, 0, 0, errors.New("WAV is not PCM")
			}
			channels = int(binary.LittleEndian.Uint16(part[2:]))
			rate = int(binary.LittleEndian.Uint32(part[4:]))
			width = int(binary.LittleEndian.Uint16(part[14:])) / 8
		case "data":
			bytesOfPCM = size
		}
		offset += 8 + size + size%2
	}
	if channels < 1 || channels > 2 || rate < 8000 || rate > 48000 || width != 2 || bytesOfPCM == 0 || bytesOfPCM%(channels*width) != 0 {
		return 0, 0, 0, errors.New("invalid PCM format or empty speech")
	}
	return bytesOfPCM / (channels * width), rate, channels, nil
}

var hidden = regexp.MustCompile(`(?im)<\s*(?:/?\s*(?:think|analysis|reasoning|tool_calls?)\b|\|)|^\s*(?:analysis|reasoning|tool_calls?)\s*:|\[(?:/?(?:analysis|reasoning|think|tool))\]|\x60{3}`)

func (p *Providers) Chat(ctx context.Context, prompt string) (string, int, error) {
	data, _, status, err := p.post(ctx, "llm", map[string]any{"model": p.config.LLMModel, "messages": []map[string]string{
		{"role": "system", "content": "Bạn là trợ lý AI. Trả lời bằng một hoặc hai câu ngắn bằng tiếng Việt. Không cung cấp thông tin doanh nghiệp chưa xác minh."},
		{"role": "user", "content": prompt},
	}})
	if err != nil {
		return "", status, err
	}
	var out struct {
		Choices []struct {
			Finish  string `json:"finish_reason"`
			Message struct {
				Content  string          `json:"content"`
				Tools    json.RawMessage `json:"tool_calls"`
				Function json.RawMessage `json:"function_call"`
			} `json:"message"`
		} `json:"choices"`
	}
	if json.Unmarshal(data, &out) != nil || len(out.Choices) == 0 {
		return "", status, errors.New("invalid chat completion response")
	}
	c := out.Choices[0]
	answer := strings.TrimSpace(c.Message.Content)
	if answer == "" || len([]rune(answer)) > 420 || hidden.MatchString(answer) || strings.Contains(answer, p.config.Key) ||
		c.Finish != "stop" || nonEmptyJSON(c.Message.Tools) || nonEmptyJSON(c.Message.Function) {
		return "", status, errors.New("no usable final assistant answer")
	}
	return answer, status, nil
}
func nonEmptyJSON(v json.RawMessage) bool {
	return len(v) > 0 && string(v) != "null" && string(v) != "[]"
}
func milliseconds(start time.Time) float64 { return float64(time.Since(start).Microseconds()) / 1000 }

func (p *Providers) VerifySTT(ctx context.Context, model string) (string, int, float64, error) {
	if p.stt == nil {
		return "", 0, 0, errors.New("STT is not configured")
	}
	speech, err := p.synthesize(ctx, "Xin chào. Đây là câu kiểm tra nhận dạng tiếng Việt.", p.config.VoiceDefaults.Consultant, 0)
	if err != nil {
		return "", 0, 0, fmt.Errorf("fixture synthesis: %w", err)
	}
	f, err := os.CreateTemp("", "call-center-stt-*.wav")
	if err != nil {
		return "", 0, 0, errors.New("could not prepare STT fixture")
	}
	defer os.Remove(f.Name())
	defer f.Close()
	if _, err = f.Write(speech.WAV); err != nil {
		return "", 0, 0, errors.New("could not write STT fixture")
	}
	if err = f.Close(); err != nil {
		return "", 0, 0, errors.New("could not finalize STT fixture")
	}
	conv, cancel := context.WithTimeout(ctx, 6*time.Second)
	defer cancel()
	out := f.Name() + ".normalized"
	defer os.Remove(out)
	cmd := exec.CommandContext(conv, "ffmpeg", "-nostdin", "-loglevel", "error", "-xerror", "-i", f.Name(), "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", "-f", "wav", out)
	if err = cmd.Run(); err != nil {
		return "", 0, 0, errors.New("could not normalize STT fixture")
	}
	start := time.Now()
	result, err := p.stt.Transcribe(ctx, out, model, p.config.Language, speech.Duration)
	if err != nil {
		var r *stt.RequestError
		if errors.As(err, &r) && r.Status > 0 {
			return "", r.Status, milliseconds(start), fmt.Errorf("GPUStack returned HTTP %d", r.Status)
		}
		return "", 0, milliseconds(start), errors.New("GPUStack STT request failed or returned invalid JSON")
	}
	if strings.TrimSpace(result.Text) == "" {
		return "", result.HTTPStatus, milliseconds(start), errors.New("GPUStack returned empty transcription")
	}
	return result.Text, result.HTTPStatus, milliseconds(start), nil
}
