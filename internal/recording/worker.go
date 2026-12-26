package recording

import (
	"context"
	"database/sql"
	"errors"
	"log"
	"os"
	"path/filepath"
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
	MaxSeconds          int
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
	ticker := time.NewTicker(time.Second)
	defer ticker.Stop()
	for ctx.Err() == nil {
		c, err := p.Store.Claim(ctx)
		if err == nil {
			status, result, detail, duration := p.process(ctx, c)
			if ctx.Err() != nil {
				return
			} // Recover the claimed job on the next startup.
			for ctx.Err() == nil {
				if err := p.Store.Finish(ctx, c.ID, status, result, detail, duration); err == nil {
					break
				}
				log.Printf("cannot persist transcription state for %s", c.ID)
				select {
				case <-ctx.Done():
					return
				case <-ticker.C:
				}
			}
			continue
		}
		if !errors.Is(err, sql.ErrNoRows) && ctx.Err() == nil {
			log.Printf("claim transcription: %v", err)
		}
		select {
		case <-ctx.Done():
			return
		case <-ticker.C:
		}
	}
}

func (p Pipeline) process(ctx context.Context, c storage.Call) (status, result, detail string, duration float64) {
	file, err := p.Original(c)
	if err != nil {
		return storage.Failed, "", "original audio could not be opened", 0
	}
	defer file.Close()
	output := filepath.Join(p.Normalized, c.ID+".wav")
	duration, err = audio.Normalize(ctx, file, c.Extension, output, p.MaxSeconds)
	if err != nil {
		return storage.Failed, "", err.Error(), 0
	}
	if p.Provider == nil {
		return storage.NotConfigured, "", "Configure GPUStack to transcribe this recording.", duration
	}
	transcription, err := p.Provider.Transcribe(ctx, output)
	if err != nil {
		return storage.Failed, "", err.Error(), duration
	}
	return storage.Completed, transcription.Text, "", duration
}
