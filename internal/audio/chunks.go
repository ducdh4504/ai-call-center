package audio

import (
	"context"
	"encoding/binary"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
)

const SampleRate = 16000
const MaxChunkSeconds = 30

type Chunk struct {
	StartSample, EndSample int64
	File                   string
}

// Split copies contiguous PCM ranges into standalone WAVs; even a long input
// needs only the standard copy buffer and a small window for silence detection.
func Split(ctx context.Context, normalized, directory string, seconds int) ([]Chunk, error) {
	if seconds < 1 || seconds > MaxChunkSeconds {
		return nil, errors.New("invalid STT chunk length")
	}
	file, err := os.Open(normalized)
	if err != nil {
		return nil, err
	}
	defer file.Close()
	frames, data, err := wavData(file)
	if err != nil {
		return nil, err
	}
	duration := int64(frames)
	limit := int64(seconds) * SampleRate
	var chunks []Chunk
	for start := int64(0); start < duration; {
		if err = ctx.Err(); err != nil {
			return nil, err
		}
		end := min(start+limit, duration)
		if end < duration && limit >= 2*SampleRate {
			end, err = quietBoundary(file, data, end)
			if err != nil {
				return nil, err
			}
		}
		name := fmt.Sprintf("segment-%05d.wav", len(chunks))
		if err = writeChunk(filepath.Join(directory, name), io.NewSectionReader(file, data+start*2, (end-start)*2), uint32(end-start)*2); err != nil {
			return nil, err
		}
		chunks = append(chunks, Chunk{StartSample: start, EndSample: end, File: name})
		start = end
	}
	return chunks, nil
}

func quietBoundary(file *os.File, data, end int64) (int64, error) {
	const window = SampleRate / 50 // 20 ms
	const windows = 75
	const threshold = 327 // approximately -40 dBFS RMS
	var pcm [2 * window]byte
	quiet := 0
	best := end
	for position := end - windows*window; position < end; position += window {
		if _, err := file.ReadAt(pcm[:], data+position*2); err != nil {
			return 0, err
		}
		var energy int64
		for i := 0; i < len(pcm); i += 2 {
			sample := int64(int16(binary.LittleEndian.Uint16(pcm[i:])))
			energy += sample * sample
		}
		if energy <= int64(window*threshold*threshold) {
			quiet++
			if quiet >= 10 {
				best = position + window
			}
		} else {
			quiet = 0
		}
	}
	return best, nil
}

func writeChunk(path string, source io.Reader, size uint32) error {
	temp, err := os.CreateTemp(filepath.Dir(path), ".chunk-*")
	if err != nil {
		return err
	}
	defer os.Remove(temp.Name())
	defer temp.Close()

	var h [44]byte
	copy(h[:], "RIFF")
	binary.LittleEndian.PutUint32(h[4:], size+36)
	copy(h[8:], "WAVEfmt ")
	binary.LittleEndian.PutUint32(h[16:], 16)
	binary.LittleEndian.PutUint16(h[20:], 1)
	binary.LittleEndian.PutUint16(h[22:], 1)
	binary.LittleEndian.PutUint32(h[24:], SampleRate)
	binary.LittleEndian.PutUint32(h[28:], SampleRate*2)
	binary.LittleEndian.PutUint16(h[32:], 2)
	binary.LittleEndian.PutUint16(h[34:], 16)
	copy(h[36:], "data")
	binary.LittleEndian.PutUint32(h[40:], size)
	if _, err = temp.Write(h[:]); err != nil {
		return err
	}
	if _, err = io.CopyN(temp, source, int64(size)); err != nil {
		return err
	}
	if err = temp.Sync(); err != nil {
		return err
	}
	if err = temp.Close(); err != nil {
		return err
	}
	return os.Rename(temp.Name(), path)
}
