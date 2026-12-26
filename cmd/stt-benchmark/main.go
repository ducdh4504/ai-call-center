// stt-benchmark times the production audio and STT functions against local, approved fixtures.
package main

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"strconv"
	"time"

	"ai-call-center/internal/audio"
	"ai-call-center/internal/stt"
)

type result struct {
	Fixture       string    `json:"fixture"`
	Model         string    `json:"model"`
	AudioSeconds  float64   `json:"audio_seconds"`
	NormalizeMS   float64   `json:"normalize_ms"`
	SplitMS       float64   `json:"split_ms"`
	ChunkSeconds  []float64 `json:"chunk_seconds"`
	InferenceMS   []float64 `json:"inference_ms"`
	HTTPStatuses  []int     `json:"http_statuses"`
	FailedChunks  int       `json:"failed_chunks"`
	TotalMS       float64   `json:"total_ms"`
	RealTimeRatio float64   `json:"real_time_factor"`
}

func main() {
	if err := run(); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}

func run() error {
	key := os.Getenv("STT_API_KEY")
	if key == "" || len(os.Args) < 2 || len(os.Args) > 4 {
		return errors.New("set the configured STT environment and pass one to three approved 1–300 second WAV fixtures")
	}
	seconds := 25
	if setting := os.Getenv("STT_CHUNK_SECONDS"); setting != "" {
		var err error
		seconds, err = strconv.Atoi(setting)
		if err != nil || seconds < 1 || seconds > audio.MaxChunkSeconds {
			return errors.New("invalid STT_CHUNK_SECONDS")
		}
	}
	client, err := stt.NewGPUStack(os.Getenv("STT_BASE_URL"), os.Getenv("STT_TRANSCRIBE_PATH"), key, 120*time.Second)
	if err != nil {
		return err
	}
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Minute)
	defer cancel()
	out := json.NewEncoder(os.Stdout)
	failed := false
	for _, path := range os.Args[1:] {
		if filepath.Ext(path) != ".wav" {
			return errors.New("only approved WAV fixtures are supported")
		}
		for _, model := range []string{"viegem-asr", "quan-transcribe-1.0"} {
			m, err := measure(ctx, client, path, model, seconds)
			if err != nil {
				return err
			}
			failed = failed || m.FailedChunks > 0
			if err := out.Encode(m); err != nil {
				return err
			}
		}
	}
	if failed {
		return errors.New("at least one inference failed")
	}
	return nil
}

func measure(ctx context.Context, client stt.Provider, path, model string, seconds int) (result, error) {
	r := result{Fixture: filepath.Base(path), Model: model}
	input, err := os.Open(path)
	if err != nil {
		return r, err
	}
	defer input.Close()
	dir, err := os.MkdirTemp("", "stt-benchmark-")
	if err != nil {
		return r, err
	}
	defer os.RemoveAll(dir)
	normalized := filepath.Join(dir, "normalized.wav")
	start := time.Now()
	r.AudioSeconds, err = audio.Normalize(ctx, input, ".wav", normalized, 300)
	if err != nil {
		return r, err
	}
	r.NormalizeMS = ms(start)
	splitStart := time.Now()
	chunks, err := audio.Split(ctx, normalized, dir, seconds)
	if err != nil {
		return r, err
	}
	r.SplitMS = ms(splitStart)
	for _, chunk := range chunks {
		duration := float64(chunk.EndSample-chunk.StartSample) / audio.SampleRate
		requestStart := time.Now()
		inference, err := client.Transcribe(ctx, filepath.Join(dir, chunk.File), model, "auto", duration)
		r.InferenceMS = append(r.InferenceMS, ms(requestStart))
		r.ChunkSeconds = append(r.ChunkSeconds, duration)
		status := inference.HTTPStatus
		if err != nil || inference.Text == "" {
			r.FailedChunks++
			var httpErr *stt.RequestError
			if errors.As(err, &httpErr) {
				status = httpErr.Status
			}
		}
		r.HTTPStatuses = append(r.HTTPStatuses, status)
	}
	r.TotalMS = ms(start)
	r.RealTimeRatio = r.TotalMS / (1000 * r.AudioSeconds)
	return r, nil
}

func ms(start time.Time) float64 {
	return float64(time.Since(start).Microseconds()) / 1000
}
