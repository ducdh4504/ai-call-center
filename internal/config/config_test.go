package config

import "testing"

func TestRecordingLimitPrecedenceAndModelAllowlist(t *testing.T) {
	t.Setenv("STT_MAX_RECORDING_SECONDS", "")
	t.Setenv("STT_MAX_AUDIO_SECONDS", "300")
	t.Setenv("STT_CHUNK_SECONDS", "25")
	t.Setenv("STT_ALLOWED_MODELS", "viegem-asr,quan-transcribe-1.0")
	t.Setenv("STT_MODEL_NAME", "quan-transcribe-1.0")
	c, err := Load()
	if err != nil || c.MaxSeconds != 300 || c.ChunkSeconds != 25 || len(c.Models) != 2 {
		t.Fatalf("legacy configuration: %v", err)
	}
	t.Setenv("STT_MAX_RECORDING_SECONDS", "1800")
	c, err = Load()
	if err != nil || c.MaxSeconds != 1800 {
		t.Fatalf("precedence failed: %v", err)
	}
	t.Setenv("STT_CHUNK_SECONDS", "31")
	if _, err = Load(); err == nil {
		t.Fatal("accepted chunk above the per-request limit")
	}
	t.Setenv("STT_CHUNK_SECONDS", "25")
	t.Setenv("STT_MODEL_NAME", "unlisted")
	if _, err = Load(); err == nil {
		t.Fatal("accepted default outside explicit allowlist")
	}
}
