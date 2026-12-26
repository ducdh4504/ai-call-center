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
	"sync"
	"syscall"
	"time"

	"ai-call-center/internal/api"
	"ai-call-center/internal/config"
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
	pipe := recording.Pipeline{Store: db, Recordings: recordings, Uploads: uploaded, Normalized: normalized,
		Provider: provider, Defaults: storage.JobOptions{Model: c.Model, Language: c.Language,
			MaxSeconds: c.MaxSeconds, ChunkSeconds: c.ChunkSeconds}}
	var workers sync.WaitGroup
	workers.Go(func() { recording.Watch(ctx, recordings, db) })
	for range c.Workers {
		workers.Go(func() { pipe.Run(ctx) })
	}

	app := &api.Server{Pipeline: pipe, Web: c.Web, ARIURL: c.ARIURL, ARIPassword: c.ARIPassword,
		AVAHealthURL: c.AVAHealthURL, UploadBytes: c.UploadBytes, Models: c.Models,
		AgentToken: os.Getenv("AVA_EVENT_TOKEN")}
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
	workers.Wait()
	if errors.Is(err, http.ErrServerClosed) {
		return nil
	}
	return err
}
