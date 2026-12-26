package config

import (
	"fmt"
	"os"
	"strconv"
	"strings"
	"time"
)

type Config struct {
	Listen, Data, Recordings, Web       string
	Provider, BaseURL, Path, Model, Key string
	ARIURL, ARIPassword, AVAHealthURL   string
	Timeout                             time.Duration
	UploadBytes                         int64
	Workers, MaxSeconds                 int
}

func env(name, fallback string) string {
	if value, ok := os.LookupEnv(name); ok {
		return value
	}
	return fallback
}

func number(name string, fallback, min, max int) (int, error) {
	value, err := strconv.Atoi(env(name, strconv.Itoa(fallback)))
	if err != nil || value < min || value > max {
		return 0, fmt.Errorf("%s must be an integer between %d and %d", name, min, max)
	}
	return value, nil
}

func Load() (Config, error) {
	c := Config{
		Listen: env("APP_LISTEN", "127.0.0.1:8080"), Data: env("APP_DATA_DIR", "data"),
		Recordings: env("RECORDINGS_DIR", "data/recordings"), Web: env("WEB_DIR", "web/dist"),
		Provider: strings.TrimSpace(env("STT_PROVIDER", "gpustack")),
		BaseURL:  strings.TrimSpace(os.Getenv("STT_BASE_URL")), Path: env("STT_TRANSCRIBE_PATH", "/v1/audio/transcriptions"),
		Model: strings.TrimSpace(os.Getenv("STT_MODEL_NAME")), Key: os.Getenv("STT_API_KEY"),
		ARIURL: os.Getenv("ARI_URL"), ARIPassword: os.Getenv("ARI_STATUS_PASSWORD"),
		AVAHealthURL: os.Getenv("AVA_HEALTH_URL"),
	}
	if c.Provider != "" && c.Provider != "gpustack" {
		return c, fmt.Errorf("STT_PROVIDER must be gpustack or empty")
	}
	var err error
	c.Workers, err = number("STT_WORKERS", 1, 1, 4)
	if err != nil {
		return c, err
	}
	c.MaxSeconds, err = number("STT_MAX_AUDIO_SECONDS", 30, 1, 300)
	if err != nil {
		return c, err
	}
	seconds, err := number("STT_TIMEOUT_SECONDS", 120, 1, 900)
	if err != nil {
		return c, err
	}
	c.Timeout = time.Duration(seconds) * time.Second
	megabytes, err := number("UPLOAD_MAX_MIB", 20, 1, 100)
	c.UploadBytes = int64(megabytes) << 20
	return c, err
}
