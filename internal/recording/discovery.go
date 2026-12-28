package recording

import (
	"context"
	"encoding/json"
	"io"
	"io/fs"
	"log"
	"os"
	"strings"
	"time"

	"ai-call-center/internal/storage"
	"ai-call-center/internal/telephony"
)

type marker struct {
	ID       string `json:"id"`
	Caller   string `json:"caller"`
	Callee   string `json:"callee"`
	Started  int64  `json:"started"`
	Answered int64  `json:"answered"`
	Ended    int64  `json:"ended"`
}

func Discover(ctx context.Context, root *os.Root, db *storage.Store) error {
	entries, err := fs.ReadDir(root.FS(), ".")
	if err != nil {
		return err
	}
	for _, entry := range entries {
		if ctx.Err() != nil {
			return ctx.Err()
		}
		id, ok := strings.CutSuffix(entry.Name(), ".ready")
		if !ok || !storage.ValidID(id) || strings.HasPrefix(id, "upload-") || !entry.Type().IsRegular() {
			continue
		}
		// Markers remain on the read-only volume so metadata can be recovered.
		if _, err := db.Get(ctx, id); err == nil {
			continue
		}
		file, err := root.Open(entry.Name())
		if err != nil {
			continue
		}
		var m marker
		err = json.NewDecoder(io.LimitReader(file, 4096)).Decode(&m)
		file.Close()
		if err != nil || m.ID != id || !valid(m) {
			continue
		}
		size, err := root.Stat(id + ".wav")
		if err != nil || !size.Mode().IsRegular() || size.Size() <= 44 {
			continue
		}
		if err := db.Insert(ctx, storage.Call{ID: id, Source: "sip", Caller: m.Caller, Callee: m.Callee,
			Started: m.Started, Answered: m.Answered, Ended: m.Ended, Duration: float64(m.Ended - m.Answered), Extension: ".wav"}); err != nil {
			return err
		}
	}
	return nil
}

func valid(m marker) bool {
	return ((telephony.IsHumanExtension(m.Caller) && telephony.IsHumanExtension(m.Callee) && m.Caller != m.Callee) ||
		(m.Callee == "7000" && telephony.IsAgentCaller(m.Caller)) ||
		(m.Caller == "9101" && m.Callee == "9102")) &&
		m.Started > 0 && m.Started <= m.Answered && m.Answered <= m.Ended
}

func Watch(ctx context.Context, root *os.Root, db *storage.Store) {
	ticker := time.NewTicker(2 * time.Second)
	defer ticker.Stop()
	for {
		if err := Discover(ctx, root, db); err != nil && ctx.Err() == nil {
			log.Printf("recording discovery: %v", err)
		}
		select {
		case <-ctx.Done():
			return
		case <-ticker.C:
		}
	}
}
