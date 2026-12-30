package main

import (
	"context"
	"errors"
	"log"
	"net/http"
	"os"
	"os/exec"
	"os/signal"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"syscall"
	"time"

	"ai-call-center/internal/aau"
	"ai-call-center/internal/api"
	"ai-call-center/internal/config"
	"ai-call-center/internal/demo"
	"ai-call-center/internal/recording"
	"ai-call-center/internal/storage"
	"ai-call-center/internal/stt"
)

func main() {
	if len(os.Args) == 2 && os.Args[1] == "healthcheck" {
		client := http.Client{Timeout: 2 * time.Second}
		response, err := client.Get("http://127.0.0.1:8080/api/health")
		if err != nil {
			os.Exit(1)
		}
		response.Body.Close()
		if response.StatusCode != http.StatusOK {
			os.Exit(1)
		}
		return
	}
	if err := run(); err != nil {
		log.Fatal(err)
	}
}

func run() error {
	c, err := config.Load()
	if err != nil {
		return err
	}
	for _, tool := range []string{"ffmpeg", "ffprobe"} {
		if _, err = exec.LookPath(tool); err != nil {
			return err
		}
	}
	var provider stt.Provider
	if c.Provider == "gpustack" && c.BaseURL != "" && c.Path != "" && c.Key != "" {
		client, err := stt.NewGPUStack(c.BaseURL, c.Path, c.Key, c.Timeout)
		if err != nil {
			return err
		}
		provider = client
	}
	uploads := filepath.Join(c.Data, "uploads")
	normalized := filepath.Join(c.Data, "normalized")
	for _, dir := range []string{c.Data, uploads, normalized} {
		if err = os.MkdirAll(dir, 0700); err != nil {
			return err
		}
	}
	recordings, err := os.OpenRoot(c.Recordings)
	if err != nil {
		return err
	}
	defer recordings.Close()
	uploaded, err := os.OpenRoot(uploads)
	if err != nil {
		return err
	}
	defer uploaded.Close()
	db, err := storage.Open(filepath.Join(c.Data, "calls.sqlite"))
	if err != nil {
		return err
	}
	defer db.Close()

	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	aauConfig, err := aau.LoadConfig()
	if err != nil {
		return err
	}
	gateway := aau.New(aauConfig)
	value := func(key, fallback string) string {
		if current := os.Getenv(key); current != "" {
			return current
		}
		return fallback
	}
	demoSeconds, err := strconv.Atoi(value("DEMO_TIMEOUT_SECONDS", "210"))
	if err != nil || demoSeconds < 60 || demoSeconds > 300 {
		return errors.New("DEMO_TIMEOUT_SECONDS must be between 60 and 300")
	}
	playbackSeconds, err := strconv.Atoi(value("DEMO_PLAYBACK_TIMEOUT_SECONDS", "120"))
	if err != nil || playbackSeconds < 10 || playbackSeconds > 300 {
		return errors.New("DEMO_PLAYBACK_TIMEOUT_SECONDS must be between 10 and 300")
	}
	speechRate, err := strconv.ParseFloat(value("TTS_SPEECH_RATE", "1.10"), 64)
	if err != nil || speechRate == 0 {
		return errors.New("TTS_SPEECH_RATE must be between 0.5 and 2.0")
	}
	models, err := demo.NewProviders(demo.ProviderConfig{STTBase: c.BaseURL, STTPath: c.Path, Language: c.Language, STTModels: c.Models,
		LLMBase: value("LLM_BASE_URL", c.BaseURL), LLMPath: value("LLM_CHAT_PATH", "/v1/chat/completions"), LLMModel: value("LLM_MODEL_NAME", "ornith-1.5-35b-a3b"),
		TTSBase: value("TTS_BASE_URL", "http://192.168.1.137"), TTSPath: value("TTS_SPEECH_PATH", "/v1/audio/speech"), TTSModel: value("TTS_MODEL_NAME", "vienue-v3-turbo-enhanced"),
		VoiceDefaults:        storage.VoiceProfiles{Consultant: os.Getenv("TTS_VOICE"), Customer: os.Getenv("DEMO_CALLER_VOICE")},
		ConsultantSpeechRate: speechRate,
		Key:                  c.Key, Timeout: min(c.Timeout, 30*time.Second)})
	if err != nil {
		return err
	}
	lab := &demo.Runner{Store: db, Root: recordings, Providers: models, Enabled: os.Getenv("DEMO_ENABLED") == "1",
		Address: "asterisk:5060", Secret: os.Getenv("DEMO_SIP_SECRET"), Timeout: time.Duration(demoSeconds) * time.Second, PlaybackTimeout: time.Duration(playbackSeconds) * time.Second}
	lab.Init(ctx)
	pipe := recording.Pipeline{Store: db, Recordings: recordings, Uploads: uploaded, Normalized: normalized,
		Provider: provider, Defaults: storage.JobOptions{Model: c.Model, Language: c.Language,
			MaxSeconds: c.MaxSeconds, ChunkSeconds: c.ChunkSeconds}}
	var workers sync.WaitGroup
	workers.Go(func() { gateway.Run(ctx) })
	workers.Go(func() { recording.Watch(ctx, recordings, db) })
	for range c.Workers {
		workers.Go(func() { pipe.Run(ctx) })
	}

	app := &api.Server{Pipeline: pipe, Web: c.Web, ARIURL: c.ARIURL, ARIPassword: c.ARIPassword,
		AVAHealthURL: c.AVAHealthURL, UploadBytes: c.UploadBytes, Models: c.Models,
		AgentToken: os.Getenv("AVA_EVENT_TOKEN"), Lab: lab, AAU: gateway,
		FeedbackEnabled: strings.EqualFold(os.Getenv("OPS_LOCAL_FEEDBACK_ENABLED"), "true"),
		SIPDisplayHost:  value("SIP_ADVERTISE_IP", "127.0.0.1"), SIPDisplayPort: value("DEMO_SIP_DISPLAY_PORT", "15060")}
	server := &http.Server{Addr: c.Listen, Handler: app.Handler(), ReadHeaderTimeout: 5 * time.Second,
		ReadTimeout: 60 * time.Second, WriteTimeout: 75 * time.Second, IdleTimeout: 60 * time.Second}
	result := make(chan error, 1)
	go func() { log.Printf("dashboard listening on %s", c.Listen); result <- server.ListenAndServe() }()
	select {
	case err = <-result:
	case <-ctx.Done():
		shutdown, cancel := context.WithTimeout(context.Background(), 8*time.Second)
		err = server.Shutdown(shutdown)
		cancel()
		if err != nil {
			_ = server.Close()
		}
	}
	stop()
	lab.Wait()
	workers.Wait()
	if errors.Is(err, http.ErrServerClosed) {
		return nil
	}
	return err
}
