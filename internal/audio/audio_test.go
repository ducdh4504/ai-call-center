package audio

import (
	"context"
	"encoding/binary"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
)

func TestNormalizationAndDurationLimit(t *testing.T) {
	if _, err := exec.LookPath("ffmpeg"); err != nil {
		t.Skip("FFmpeg is unavailable on this test host")
	}
	dir := t.TempDir()
	source := filepath.Join(dir, "input.wav")
	output := filepath.Join(dir, "output.wav")
	ctx := context.Background()
	if data, err := exec.Command("ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i",
		"sine=frequency=440:duration=1.25:sample_rate=8000", "-ac", "2", source).CombinedOutput(); err != nil {
		t.Fatalf("create test fixture: %v (%s)", err, data)
	}
	input, err := os.Open(source)
	if err != nil {
		t.Fatal(err)
	}
	defer input.Close()
	if d, err := Normalize(ctx, input, ".wav", output, 2); err != nil || d != 1.25 {
		t.Fatalf("duration=%v, %v", d, err)
	}
	if _, err := input.Seek(0, 0); err != nil {
		t.Fatal(err)
	}
	if _, err := Normalize(ctx, input, ".wav", output, 1); err == nil || !strings.Contains(err.Error(), "unsupported duration") {
		t.Fatalf("expected explicit duration error, got %v", err)
	}
	if frames, err := wavFrames(output); err != nil || frames != 20000 {
		t.Fatalf("preserved output: %d, %v", frames, err)
	}
}

func TestRejectsEmptyAndTruncatedWAV(t *testing.T) {
	raw := []byte("RIFF\x00\x00\x00\x00WAVEfmt \x10\x00\x00\x00\x01\x00\x01\x00\x80\x3e\x00\x00\x00\x7d\x00\x00\x02\x00\x10\x00data\x00\x00\x00\x00")
	path := filepath.Join(t.TempDir(), "invalid.wav")
	for _, size := range []uint32{0, 100} {
		binary.LittleEndian.PutUint32(raw[40:], size)
		if err := os.WriteFile(path, raw, 0600); err != nil {
			t.Fatal(err)
		}
		if _, err := wavFrames(path); err == nil {
			t.Fatalf("invalid WAV size %d accepted", size)
		}
	}
}
