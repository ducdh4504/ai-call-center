package config

import (
	"fmt"
	"os"
	"regexp"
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
	Workers, MaxSeconds, ChunkSeconds   int
	Models                              []string
	Language                            string
}

var modelName = regexp.MustCompile("^[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,127}$")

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
	limitSetting := "STT_MAX_RECORDING_SECONDS"
	if os.Getenv(limitSetting) == "" && os.Getenv("STT_MAX_AUDIO_SECONDS") != "" {
		limitSetting = "STT_MAX_AUDIO_SECONDS"
	}
	c.MaxSeconds = 1800
	if os.Getenv(limitSetting) != "" {
		if c.MaxSeconds, err = number(limitSetting, 1800, 1, 7200); err != nil {
			return c, err
		}
	}
	c.ChunkSeconds, err = number("STT_CHUNK_SECONDS", 25, 1, 30)
	if err != nil {
		return c, err
	}
	allowlist := strings.TrimSpace(os.Getenv("STT_ALLOWED_MODELS"))
	if !modelName.MatchString(c.Model) && c.Model != "" {
		return c, fmt.Errorf("invalid STT_MODEL_NAME")
	}
	if allowlist == "" {
		allowlist = "viegem-asr,quan-transcribe-1.0"
		if c.Model != "" {
			allowlist += "," + c.Model
		}
	}
	seen := make(map[string]bool)
	for _, item := range strings.Split(allowlist, ",") {
		model := strings.TrimSpace(item)
		if !modelName.MatchString(model) {
			return c, fmt.Errorf("STT_ALLOWED_MODELS must contain valid comma-separated model names")
		}
		if !seen[model] {
			c.Models = append(c.Models, model)
			seen[model] = true
		}
	}
	if c.Model != "" && !seen[c.Model] {
		return c, fmt.Errorf("STT_MODEL_NAME must be in STT_ALLOWED_MODELS")
	}
	c.Language = strings.TrimSpace(env("STT_LANGUAGE", "auto"))
	seconds, err := number("STT_TIMEOUT_SECONDS", 120, 1, 900)
	if err != nil {
		return c, err
	}
	c.Timeout = time.Duration(seconds) * time.Second
	megabytes, err := number("UPLOAD_MAX_MIB", 20, 1, 100)
	c.UploadBytes = int64(megabytes) << 20
	return c, err
}
