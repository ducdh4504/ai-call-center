package audio

import (
	"context"
	"encoding/binary"
	"errors"
	"fmt"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"time"
)

func Format(extension string) string {
	switch extension {
	case ".wav":
		return "wav"
	case ".mp3":
		return "mp3"
	case ".flac":
		return "flac"
	case ".ogg":
		return "ogg"
	default:
		return ""
	}
}

func Probe(ctx context.Context, input *os.File, extension string) error {
	ctx, cancel := context.WithTimeout(ctx, 5*time.Second)
	defer cancel()
	command := exec.CommandContext(ctx, "ffprobe", "-v", "error", "-protocol_whitelist", "pipe",
		"-f", Format(extension), "-select_streams", "a:0", "-read_intervals", "%+#1",
		"-show_packets", "-show_entries", "packet=size",
		"-of", "csv=p=0", "pipe:0")
	command.Stdin = input
	output, err := command.Output()
	firstSize, parseErr := strconv.Atoi(strings.SplitN(strings.TrimSpace(string(output)), ",", 2)[0])
	if err != nil || parseErr != nil || firstSize <= 0 {
		return errors.New("file does not contain readable audio in the declared format")
	}
	return nil
}

func Normalize(ctx context.Context, input *os.File, extension, output string, maxSeconds int) (float64, error) {
	ctx, cancel := context.WithTimeout(ctx, 2*time.Minute)
	defer cancel()
	temp, err := os.CreateTemp(filepath.Dir(output), ".normalize-*.wav")
	if err != nil {
		return 0, err
	}
	name := temp.Name()
	temp.Close()
	defer os.Remove(name)
	command := exec.CommandContext(ctx, "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-xerror",
		"-protocol_whitelist", "pipe", "-threads", "1", "-f", Format(extension), "-i", "pipe:0",
		"-map", "0:a:0", "-vn", "-sn", "-dn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le",
		"-t", strconv.Itoa(maxSeconds+1), "-f", "wav", "-y", name)
	command.Stdin = input
	// Keep provider-independent errors useful without storing paths or arbitrary stderr.
	if err = command.Run(); err != nil {
		if ctx.Err() != nil {
			return 0, fmt.Errorf("audio normalization: %w", ctx.Err())
		}
		if errors.Is(err, exec.ErrNotFound) {
			return 0, errors.New("FFmpeg is unavailable")
		}
		return 0, fmt.Errorf("FFmpeg could not decode audio: %w", err)
	}
	frames, err := wavFrames(name)
	if err != nil {
		return 0, err
	}
	if frames > uint32(maxSeconds*16000) {
		return 0, fmt.Errorf("unsupported duration: audio exceeds the %d-second recording limit", maxSeconds)
	}
	return float64(frames) / 16000, os.Rename(name, output)
}

func wavFrames(path string) (uint32, error) {
	file, err := os.Open(path)
	if err != nil {
		return 0, err
	}
	defer file.Close()
	frames, _, err := wavData(file)
	return frames, err
}

func wavData(file *os.File) (uint32, int64, error) {
	info, err := file.Stat()
	if err != nil {
		return 0, 0, err
	}
	var header [12]byte
	if _, err = io.ReadFull(file, header[:]); err != nil ||
		string(header[:4]) != "RIFF" || string(header[8:]) != "WAVE" {
		return 0, 0, errors.New("FFmpeg output is not a WAV")
	}
	validFormat := false
	var chunk [8]byte
	for {
		if _, err = io.ReadFull(file, chunk[:]); err != nil {
			return 0, 0, errors.New("WAV has no audio data")
		}
		size := binary.LittleEndian.Uint32(chunk[4:])
		offset, err := file.Seek(0, io.SeekCurrent)
		if err != nil || offset+int64(size) > info.Size() {
			return 0, 0, errors.New("WAV contains a truncated chunk")
		}
		switch string(chunk[:4]) {
		case "fmt ":
			var pcm [16]byte
			if size < 16 {
				return 0, 0, errors.New("invalid PCM header")
			}
			if _, err := io.ReadFull(file, pcm[:]); err != nil {
				return 0, 0, err
			}
			validFormat = binary.LittleEndian.Uint16(pcm[:2]) == 1 &&
				binary.LittleEndian.Uint16(pcm[2:4]) == 1 && binary.LittleEndian.Uint32(pcm[4:8]) == 16000 &&
				binary.LittleEndian.Uint16(pcm[14:]) == 16
		case "data":
			if !validFormat || size < 2 || size%2 != 0 {
				return 0, 0, errors.New("WAV is empty or has invalid PCM audio")
			}
			return size / 2, offset, nil
		}
		if _, err = file.Seek(offset+int64(size)+int64(size%2), io.SeekStart); err != nil {
			return 0, 0, err
		}
	}
}
