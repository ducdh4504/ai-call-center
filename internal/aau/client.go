package aau

import (
	"bufio"
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"mime"
	"net/http"
	"strings"
	"sync/atomic"
	"time"
)

const Endpoint = "https://chatbotv2.hocvienaau.edu.vn/api/mcp"
const Protocol = "2025-06-18"

type failure string

func (f failure) Error() string { return string(f) }

const (
	unavailable   failure = "connection_unavailable"
	unauthorized  failure = "authentication_failed"
	protocolError failure = "invalid_mcp_response"
	expired       failure = "session_expired"
	retryable     failure = "upstream_busy"
	oversized     failure = "response_limit"
)

type client struct {
	url, key string
	http     *http.Client
	ids      atomic.Uint64
}

type wireResponse struct {
	Version string          `json:"jsonrpc"`
	ID      uint64          `json:"id"`
	Result  json.RawMessage `json:"result"`
	Error   json.RawMessage `json:"error"`
}

func (c *client) rpc(ctx context.Context, session, method string, params any, limit int) (json.RawMessage, string, error) {
	id := c.ids.Add(1)
	raw, newSession, err := c.exchange(ctx, session, method, params, id, limit)
	if method == "tools/call" && ctx.Err() != nil {
		// HTTP cancellation alone does not signal cancellation to a stateful MCP server.
		cancelCtx, cancel := context.WithTimeout(context.WithoutCancel(ctx), 250*time.Millisecond)
		defer cancel()
		_, _, _ = c.exchange(cancelCtx, session, "notifications/cancelled", map[string]uint64{"requestId": id}, 0, 256)
	}
	return raw, newSession, err
}

func (c *client) exchange(ctx context.Context, session, method string, params any, id uint64, limit int) (json.RawMessage, string, error) {
	payload := map[string]any{"jsonrpc": "2.0", "method": method}
	if params != nil {
		payload["params"] = params
	}
	if id != 0 {
		payload["id"] = id
	}
	body, err := json.Marshal(payload)
	if err != nil {
		return nil, "", protocolError
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, c.url, bytes.NewReader(body))
	if err != nil {
		return nil, "", protocolError
	}
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("Accept", "application/json, text/event-stream")
	req.Header.Set("x-api-key", c.key)
	if method != "initialize" {
		req.Header.Set("MCP-Protocol-Version", Protocol)
	}
	if session != "" {
		req.Header.Set("Mcp-Session-Id", session)
	}
	res, err := c.http.Do(req)
	if err != nil {
		if ctx.Err() != nil {
			return nil, "", ctx.Err()
		}
		return nil, "", unavailable
	}
	defer res.Body.Close()
	switch res.StatusCode {
	case 401, 403:
		return nil, "", unauthorized
	case 404:
		if session != "" {
			return nil, "", expired
		}
		return nil, "", protocolError
	case 429, 502, 503, 504:
		return nil, "", retryable
	}
	if id == 0 {
		if res.StatusCode == http.StatusAccepted {
			return nil, "", nil
		}
		return nil, "", protocolError
	}
	if res.StatusCode != http.StatusOK {
		return nil, "", protocolError
	}
	next := res.Header.Get("Mcp-Session-Id")
	if len(next) > 256 || strings.IndexFunc(next, func(r rune) bool { return r < 33 || r > 126 }) >= 0 {
		return nil, "", protocolError
	}
	media, _, _ := mime.ParseMediaType(res.Header.Get("Content-Type"))
	reader := &io.LimitedReader{R: res.Body, N: int64(limit) + 1}
	var out json.RawMessage
	switch media {
	case "application/json":
		data, readErr := io.ReadAll(reader)
		if readErr == nil {
			out, err = decodeReply(data, id)
		} else {
			err = readErr
		}
	case "text/event-stream":
		out, err = readStream(reader, id, limit)
	default:
		err = protocolError
	}
	if reader.N == 0 {
		return nil, "", oversized
	}
	if ctx.Err() != nil {
		return nil, "", ctx.Err()
	}
	if err != nil || len(out) == 0 {
		return nil, "", protocolError
	}
	return out, next, nil
}

func decodeReply(raw []byte, id uint64) (json.RawMessage, error) {
	var reply wireResponse
	if json.Unmarshal(raw, &reply) != nil || reply.Version != "2.0" {
		return nil, protocolError
	}
	if reply.ID == 0 {
		return nil, nil
	}
	if reply.ID != id || len(reply.Error) > 0 || len(reply.Result) == 0 {
		return nil, protocolError
	}
	return reply.Result, nil
}

func readStream(r io.Reader, id uint64, limit int) (json.RawMessage, error) {
	scanner := bufio.NewScanner(r)
	scanner.Buffer(make([]byte, min(4096, limit)), limit+1)
	var data []string
	for scanner.Scan() {
		line := scanner.Text()
		if strings.HasPrefix(line, "data:") {
			data = append(data, strings.TrimPrefix(strings.TrimPrefix(line, "data:"), " "))
		}
		if line == "" && len(data) != 0 {
			out, err := decodeReply([]byte(strings.Join(data, "\n")), id)
			if out != nil || err != nil {
				return out, err
			}
			data = nil
		}
	}
	if len(data) != 0 {
		return decodeReply([]byte(strings.Join(data, "\n")), id)
	}
	return nil, scanner.Err()
}

func ErrorCode(err error) string {
	if err == nil {
		return ""
	}
	if errors.Is(err, context.DeadlineExceeded) {
		return "timeout"
	}
	if errors.Is(err, context.Canceled) {
		return "cancelled"
	}
	var known failure
	if errors.As(err, &known) {
		return string(known)
	}
	return "internal_error"
}

func publicIdentifier(s string) string {
	if len(s) > 64 || strings.IndexFunc(s, func(r rune) bool {
		return !(r >= '0' && r <= '9' || r >= 'a' && r <= 'z' || r >= 'A' && r <= 'Z' || strings.ContainsRune("._- ", r))
	}) >= 0 {
		return ""
	}
	return s
}
