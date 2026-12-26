package api

import (
	"fmt"
	"io"

	"ai-call-center/internal/storage"
)

func audioTime(ms int64) string {
	return fmt.Sprintf("%02d:%02d:%02d.%03d", ms/3600000, ms/60000%60, ms/1000%60, ms%1000)
}

func writeText(w io.Writer, result storage.Result) {
	model := result.Model
	if model == "" {
		model = "Unknown"
	}
	fmt.Fprintf(w, "Recording %s\nJob %d\nModel %s\nDuration %.3f seconds\nStatus %s\n",
		result.CallID, result.ID, model, result.Duration, result.Status)
	if result.Incomplete {
		fmt.Fprintln(w, "INCOMPLETE TRANSCRIPT")
	}
	fmt.Fprintln(w)
	if len(result.Segments) == 0 {
		fmt.Fprintln(w, result.Transcript)
		return
	}
	for _, p := range result.Segments {
		fmt.Fprintf(w, "[%s - %s] %s\n", audioTime(p.StartMS), audioTime(p.EndMS), p.Status)
		if p.Status == storage.Completed {
			fmt.Fprintln(w, p.Text)
		}
		fmt.Fprintln(w)
	}
}
