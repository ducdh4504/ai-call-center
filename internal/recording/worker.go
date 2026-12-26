package recording

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"log"
	"os"
	"path/filepath"
	"strconv"
	"time"

	"ai-call-center/internal/audio"
	"ai-call-center/internal/storage"
	"ai-call-center/internal/stt"
)

type Pipeline struct {
	Store               *storage.Store
	Recordings, Uploads *os.Root
	Normalized          string
	Provider            stt.Provider
	Defaults            storage.JobOptions
}

func (p Pipeline) Original(c storage.Call) (*os.File, error) {
	if !storage.ValidID(c.ID) || audio.Format(c.Extension) == "" {
		return nil, os.ErrNotExist
	}
	root := p.Recordings
	if c.Source == "upload" {
		root = p.Uploads
	}
	file, err := root.Open(c.ID + c.Extension)
	if err != nil {
		return nil, err
	}
	stat, err := file.Stat()
	if err != nil || !stat.Mode().IsRegular() {
		file.Close()
		return nil, os.ErrNotExist
	}
	return file, nil
}

func (p Pipeline) Run(ctx context.Context) {
	for ctx.Err() == nil {
		j, c, err := p.Store.ClaimJob(ctx, p.Defaults)
		if err == nil {
			p.process(ctx, j, c)
			continue
		}
		if !errors.Is(err, sql.ErrNoRows) && ctx.Err() == nil {
			log.Printf("claim transcription job: %v", err)
		}
		wait(ctx, time.Second)
	}
}

func wait(ctx context.Context, delay time.Duration) bool {
	t := time.NewTimer(delay)
	defer t.Stop()
	select {
	case <-ctx.Done():
		return false
	case <-t.C:
		return true
	}
}

// Retry database writes without sending the audio to GPUStack again.
func persist(ctx context.Context, operation func() error) bool {
	for ctx.Err() == nil {
		if err := operation(); err == nil {
			return true
		} else {
			log.Printf("transcription state update: %v", err)
		}
		if !wait(ctx, time.Second) {
			break
		}
	}
	return false
}

func (p Pipeline) process(ctx context.Context, j storage.Job, c storage.Call) {
	finish := func(status, detail string) {
		persist(ctx, func() error { return p.Store.FinishJob(ctx, j, status, detail) })
	}
	dir := filepath.Join(p.Normalized, "job-"+strconv.FormatInt(j.ID, 10))
	if j.Total == 0 {
		pieces, duration, err := p.prepare(ctx, j, c, dir)
		if err != nil {
			finish(storage.Failed, err.Error())
			return
		}
		if !persist(ctx, func() error { return p.Store.Plan(ctx, j, pieces, duration) }) {
			return
		}
		j.Total, j.Duration = len(pieces), duration
	}
	if p.Provider == nil || j.Model == "" {
		finish(storage.NotConfigured, "Configure GPUStack and select a model to transcribe this recording.")
		return
	}
	for ctx.Err() == nil {
		piece, err := p.Store.NextSegment(ctx, j.ID)
		if errors.Is(err, sql.ErrNoRows) {
			finish("", "")
			return
		}
		if err != nil {
			log.Printf("read next transcription segment: %v", err)
			wait(ctx, time.Second)
			continue
		}
		if !p.transcribe(ctx, j, piece, dir) {
			return
		}
	}
}

func (p Pipeline) prepare(ctx context.Context, j storage.Job, c storage.Call, dir string) ([]storage.Segment, float64, error) {
	if err := os.MkdirAll(dir, 0700); err != nil {
		return nil, 0, errors.New("could not create transcription audio storage")
	}
	source, err := p.Original(c)
	if err != nil {
		return nil, 0, errors.New("original audio could not be opened")
	}
	defer source.Close()
	normalized := filepath.Join(dir, "normalized.wav")
	duration, err := audio.Normalize(ctx, source, c.Extension, normalized, j.MaxSeconds)
	if err != nil {
		var pathError *os.PathError
		if errors.As(err, &pathError) {
			return nil, 0, errors.New("could not store normalized audio")
		}
		return nil, 0, err
	}
	chunks, err := audio.Split(ctx, normalized, dir, j.ChunkSeconds)
	if err != nil {
		return nil, 0, errors.New("could not split normalized audio")
	}
	pieces := make([]storage.Segment, len(chunks))
	for i, chunk := range chunks {
		pieces[i] = storage.Segment{Index: i, StartSample: chunk.StartSample, EndSample: chunk.EndSample,
			StartMS: chunk.StartSample * 1000 / audio.SampleRate, EndMS: (chunk.EndSample*1000 + audio.SampleRate - 1) / audio.SampleRate, AudioRef: chunk.File}
	}
	return pieces, duration, nil
}

const maxAttempts = 3

func (p Pipeline) transcribe(ctx context.Context, j storage.Job, piece storage.Segment, dir string) bool {
	save := func(status string, result stt.TranscriptionResult, detail string, retryAt int64) bool {
		return persist(ctx, func() error {
			return p.Store.SaveSegment(ctx, piece.ID, status, result.Text, result.Timestamps, detail, retryAt)
		})
	}
	if piece.CycleAttempts >= maxAttempts {
		return save(storage.Failed, stt.TranscriptionResult{}, "Automatic attempts exhausted after interruption. Retry this segment manually.", 0)
	}
	if delay := time.Until(time.UnixMilli(piece.RetryAt)); delay > 0 && !wait(ctx, delay) {
		return false
	}
	duration := float64(piece.EndSample-piece.StartSample) / audio.SampleRate
	if piece.AudioRef != fmt.Sprintf("segment-%05d.wav", piece.Index) || duration <= 0 ||
		duration > float64(min(j.ChunkSeconds, audio.MaxChunkSeconds)) {
		return save(storage.Failed, stt.TranscriptionResult{}, "The saved segment reference or duration is invalid.", 0)
	}
	if !persist(ctx, func() error { return p.Store.BeginSegment(ctx, piece.ID) }) {
		return false
	}
	result, err := p.Provider.Transcribe(ctx, filepath.Join(dir, piece.AudioRef), j.Model, j.Language, duration)
	if ctx.Err() != nil {
		return false
	}
	if err == nil {
		return save(storage.Completed, result, "", 0)
	}
	var failure *stt.RequestError
	if errors.As(err, &failure) && failure.Temporary && piece.CycleAttempts+1 < maxAttempts && failure.RetryAfter <= 10*time.Second {
		backoff := time.Second * time.Duration(1<<piece.CycleAttempts)
		return save(storage.Pending, stt.TranscriptionResult{}, err.Error(), time.Now().Add(max(backoff, failure.RetryAfter)).UnixMilli())
	}
	if !save(storage.Failed, stt.TranscriptionResult{}, err.Error(), 0) {
		return false
	}
	if failure != nil && (failure.Status == 401 || failure.Status == 403 || failure.Status == 429) {
		return persist(ctx, func() error {
			return p.Store.FailPending(ctx, j.ID, "Request deferred after GPUStack rejected a previous segment. "+err.Error())
		})
	}
	return true
}
