package aau

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"os"
	"sort"
	"strconv"
	"strings"
	"sync"
	"time"
)

type Config struct {
	Enabled               bool
	URL, Key              string
	Discovery, Tool, Turn time.Duration
	MaxCalls, MaxBytes    int
}

func LoadConfig() (Config, error) {
	c := Config{Enabled: strings.EqualFold(os.Getenv("AAU_MCP_ENABLED"), "true"), URL: os.Getenv("AAU_MCP_URL"), Key: os.Getenv("AAU_MCP_API_KEY")}
	if c.URL == "" {
		c.URL = Endpoint
	}
	if c.Enabled && (c.URL != Endpoint || strings.ContainsAny(c.Key, "\r\n")) {
		return Config{}, errors.New("invalid AAU MCP endpoint or credential format")
	}
	values := []struct {
		name                string
		fallback, low, high int
	}{
		{"AAU_MCP_DISCOVERY_SECONDS", 8, 2, 15}, {"AAU_MCP_TOOL_SECONDS", 6, 1, 15},
		{"AAU_MCP_TURN_SECONDS", 22, 5, 40}, {"AAU_MCP_MAX_CALLS", 3, 1, 5}, {"AAU_MCP_MAX_RESULT_BYTES", 32768, 4096, 65536},
	}
	n := make([]int, len(values))
	for i, v := range values {
		n[i] = v.fallback
		if raw := os.Getenv(v.name); raw != "" {
			value, err := strconv.Atoi(raw)
			if err != nil || value < v.low || value > v.high {
				return Config{}, errors.New("invalid " + v.name)
			}
			n[i] = value
		}
	}
	c.Discovery, c.Tool, c.Turn = time.Duration(n[0])*time.Second, time.Duration(n[1])*time.Second, time.Duration(n[2])*time.Second
	c.MaxCalls, c.MaxBytes = n[3], n[4]
	return c, nil
}

type Status struct {
	Enabled            bool   `json:"enabled"`
	Configured         bool   `json:"configured"`
	Reachable          bool   `json:"reachable"`
	Authenticated      bool   `json:"authenticated"`
	Discovered         bool   `json:"discovered"`
	Server             string `json:"server,omitempty"`
	Version            string `json:"server_version,omitempty"`
	Protocol           string `json:"protocol,omitempty"`
	Checked            int64  `json:"checked_ms,omitempty"`
	Synced             int64  `json:"synced_ms,omitempty"`
	Verified           int64  `json:"verified_ms,omitempty"`
	Code               string `json:"error_code,omitempty"`
	Tools              int    `json:"approved_tools"`
	ResourcesSupported bool   `json:"resources_supported"`
}

type Gateway struct {
	Config   Config
	client   *client
	syncLock sync.Mutex
	mu       sync.RWMutex
	slots    chan struct{}
	status   Status
	session  string
	registry map[string]tool
}

func New(c Config) *Gateway {
	h := &http.Client{CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
	return &Gateway{Config: c, client: &client{url: c.URL, key: c.Key, http: h}, slots: make(chan struct{}, 4),
		status: Status{Enabled: c.Enabled, Configured: c.Enabled && c.Key != ""}}
}

func (g *Gateway) Status() Status { g.mu.RLock(); defer g.mu.RUnlock(); return g.status }

func (g *Gateway) Run(ctx context.Context) {
	if !g.Status().Configured {
		return
	}
	g.Refresh(ctx)
	timer := time.NewTicker(2 * time.Minute)
	defer timer.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case <-timer.C:
			g.Refresh(ctx)
		}
	}
}

func (g *Gateway) Refresh(ctx context.Context) Status {
	old := g.Status()
	if !old.Configured || !g.syncLock.TryLock() {
		return old
	}
	defer g.syncLock.Unlock()
	// Avoid opening a new discovery exchange per click.
	if time.Since(time.UnixMilli(old.Checked)) < 5*time.Second {
		return old
	}
	ctx, cancel := context.WithTimeout(ctx, g.Config.Discovery)
	defer cancel()
	next := Status{Enabled: true, Configured: true, Checked: time.Now().UnixMilli()}
	session, registry, err := g.discover(ctx, &next)
	next.Code = ErrorCode(err)
	if errors.Is(err, unauthorized) {
		next.Authenticated = false
	}
	g.mu.Lock()
	defer g.mu.Unlock()
	next.Verified = g.status.Verified
	next.Synced = g.status.Synced
	if err == nil {
		next.Synced = time.Now().UnixMilli()
	}
	g.status, g.session, g.registry = next, session, registry
	return next
}

func (g *Gateway) discover(ctx context.Context, status *Status) (string, map[string]tool, error) {
	raw, session, err := g.client.rpc(ctx, "", "initialize", map[string]any{"protocolVersion": Protocol, "capabilities": map[string]any{},
		"clientInfo": map[string]string{"name": "aau-call-center", "version": "0.4.0"}}, 128<<10)
	status.Reachable = err == nil || errors.Is(err, unauthorized) || errors.Is(err, protocolError) || errors.Is(err, retryable) || errors.Is(err, oversized)
	if err != nil {
		return "", nil, err
	}
	var init struct {
		Protocol     string                         `json:"protocolVersion"`
		Server       struct{ Name, Version string } `json:"serverInfo"`
		Capabilities map[string]json.RawMessage     `json:"capabilities"`
	}
	if json.Unmarshal(raw, &init) != nil || init.Protocol == "" {
		return "", nil, protocolError
	}
	status.Authenticated = true
	status.Server, status.Version = publicIdentifier(init.Server.Name), publicIdentifier(init.Server.Version)
	status.Protocol = publicIdentifier(init.Protocol)
	if strings.Contains(status.Server, g.Config.Key) {
		status.Server = ""
	}
	if strings.Contains(status.Version, g.Config.Key) {
		status.Version = ""
	}
	if strings.Contains(status.Protocol, g.Config.Key) {
		status.Protocol = ""
	}
	_, status.ResourcesSupported = init.Capabilities["resources"]
	if init.Protocol != Protocol {
		return "", nil, failure("unsupported_protocol")
	}
	if _, _, err = g.client.exchange(ctx, session, "notifications/initialized", nil, 0, 256); err != nil {
		return "", nil, err
	}
	registry := map[string]tool{}
	seen := map[string]bool{}
	cursor := ""
	cursors := map[string]bool{}
	for range 8 {
		params := map[string]string{}
		if cursor != "" {
			params["cursor"] = cursor
		}
		raw, _, err = g.client.rpc(ctx, session, "tools/list", params, 256<<10)
		if err != nil {
			return "", nil, err
		}
		var page struct {
			Tools []remoteTool
			Next  string `json:"nextCursor"`
		}
		if json.Unmarshal(raw, &page) != nil || page.Tools == nil {
			return "", nil, protocolError
		}
		for _, r := range page.Tools {
			if seen[r.Name] {
				delete(registry, r.Name)
				continue
			}
			seen[r.Name] = true
			if t, ok := compileTool(r); ok {
				registry[r.Name] = t
			}
		}
		cursor = page.Next
		if cursor == "" {
			status.Discovered, status.Tools = true, len(registry)
			return session, registry, nil
		}
		if len(cursor) > 512 || cursors[cursor] {
			return "", nil, protocolError
		}
		cursors[cursor] = true
	}
	return "", nil, protocolError
}

func (g *Gateway) Tools() []Descriptor {
	g.mu.RLock()
	defer g.mu.RUnlock()
	out := []Descriptor{}
	if !g.status.Discovered || time.Since(time.UnixMilli(g.status.Synced)) > 5*time.Minute {
		return out
	}
	for _, t := range g.registry {
		out = append(out, t.descriptor)
	}
	sort.Slice(out, func(i, j int) bool { return out[i].Name < out[j].Name })
	return out
}

type Result struct {
	Content any `json:"content"`
}

func (g *Gateway) Call(ctx context.Context, name string, arguments map[string]any) (Result, error) {
	g.mu.RLock()
	t, ok := g.registry[name]
	session := g.session
	current := g.status
	g.mu.RUnlock()
	if !ok || !current.Discovered || time.Since(time.UnixMilli(current.Synced)) > 5*time.Minute {
		return Result{}, failure("tool_unavailable")
	}
	args, err := t.arguments(arguments, g.Config.Key)
	if err != nil {
		return Result{}, err
	}
	select {
	case g.slots <- struct{}{}:
		defer func() { <-g.slots }()
	case <-ctx.Done():
		return Result{}, ctx.Err()
	default:
		return Result{}, failure("gateway_busy")
	}
	ctx, cancel := context.WithTimeout(ctx, g.Config.Tool)
	defer cancel()
	var raw json.RawMessage
	for attempt := 0; attempt < 2; attempt++ {
		raw, _, err = g.client.rpc(ctx, session, "tools/call", map[string]any{"name": name, "arguments": args}, g.Config.MaxBytes)
		if !errors.Is(err, retryable) || attempt == 1 {
			break
		}
		timer := time.NewTimer(125 * time.Millisecond)
		select {
		case <-ctx.Done():
			timer.Stop()
			return Result{}, ctx.Err()
		case <-timer.C:
		}
	}
	if err != nil {
		if errors.Is(err, expired) || errors.Is(err, unauthorized) {
			g.mu.Lock()
			if g.status.Synced == current.Synced {
				g.status.Discovered, g.status.Tools, g.status.Code = false, 0, ErrorCode(err)
				if errors.Is(err, unauthorized) {
					g.status.Authenticated = false
				}
				g.registry = nil
			}
			g.mu.Unlock()
		}
		return Result{}, err
	}
	return normalize(raw, g.Config.Key, g.Config.MaxBytes)
}

func (g *Gateway) Verify(ctx context.Context) error {
	result, err := g.Call(ctx, "aau_match_academy_by_goal", map[string]any{"goal_or_interest": "Học kỹ thuật làm bánh cơ bản"})
	if err == nil {
		content := result.Content
		if blocks, ok := content.([]any); ok && len(blocks) == 1 {
			content = blocks[0]
		}
		record, _ := content.(map[string]any)
		academy, _ := record["matched_academy"].(map[string]any)
		name, _ := academy["name"].(string)
		if record["status"] != "ok" || academy["is_active"] != true || strings.TrimSpace(name) == "" {
			return failure("academy_match_unverified")
		}
	}
	if err == nil {
		g.mu.Lock()
		g.status.Verified = time.Now().UnixMilli()
		g.mu.Unlock()
	}
	return err
}
