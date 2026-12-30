package aau

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"os"
	"reflect"
	"sort"
	"strconv"
	"strings"
	"sync"
	"time"
)

type Config struct {
	Enabled                bool
	URL, Key               string
	Discovery, Tool, Turn  time.Duration
	MaxCalls, MaxBytes     int
	CacheEntries           int
	ReferenceTTL           time.Duration
	RoadmapTTL, TuitionTTL time.Duration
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
		{"AAU_MCP_TURN_SECONDS", 80, 5, 180}, {"AAU_MCP_MAX_CALLS", 12, 1, 24}, {"AAU_MCP_MAX_RESULT_BYTES", 32768, 4096, 65536},
		{"AAU_MCP_CACHE_ENTRIES", 128, 0, 512}, {"AAU_MCP_REFERENCE_TTL_SECONDS", 300, 0, 900},
		{"AAU_MCP_ROADMAP_TTL_SECONDS", 120, 0, 300}, {"AAU_MCP_TUITION_TTL_SECONDS", 30, 0, 120},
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
	c.CacheEntries = n[5]
	c.ReferenceTTL, c.RoadmapTTL, c.TuitionTTL = time.Duration(n[6])*time.Second, time.Duration(n[7])*time.Second, time.Duration(n[8])*time.Second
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
	cache    lookupCache
	revision uint64
}

const providerSlots = 4

func New(c Config) *Gateway {
	h := &http.Client{CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
	return &Gateway{Config: c, client: &client{url: c.URL, key: c.Key, http: h}, slots: make(chan struct{}, providerSlots),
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
	if err != nil || !sameRegistry(g.registry, registry) {
		g.resetCache()
	}
	g.status, g.session, g.registry = next, session, registry
	return next
}

func (g *Gateway) discover(ctx context.Context, status *Status) (string, map[string]tool, error) {
	raw, session, err := g.client.rpc(ctx, "", "initialize", map[string]any{"protocolVersion": Protocol, "capabilities": map[string]any{},
		"clientInfo": map[string]string{"name": "aau-call-center", "version": "0.4.2"}}, 128<<10)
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
	Content any            `json:"content"`
	Lookup  *LookupMetrics `json:"lookup,omitempty"`
}

func (g *Gateway) Call(ctx context.Context, name string, arguments map[string]any) (Result, error) {
	return g.call(ctx, name, arguments, true)
}

func (g *Gateway) call(ctx context.Context, name string, arguments map[string]any, cacheAllowed bool) (Result, error) {
	g.mu.RLock()
	t, ok := g.registry[name]
	session := g.session
	current := g.status
	revision := g.revision
	g.mu.RUnlock()
	if !ok || !current.Discovered || time.Since(time.UnixMilli(current.Synced)) > 5*time.Minute {
		return Result{}, failure("tool_unavailable")
	}
	args, err := t.arguments(arguments, g.Config.Key)
	if err != nil {
		return Result{}, err
	}
	fetch := func(ctx context.Context) (Result, error) {
		return g.callUpstream(ctx, name, args, session, current.Synced)
	}
	ttl := g.Config.cacheTTL(name)
	if !cacheAllowed || ttl == 0 || g.Config.CacheEntries == 0 {
		result, err := fetch(ctx)
		if result.Lookup != nil {
			result.Lookup.Cache = "bypass"
		}
		return result, err
	}
	// args have been schema-validated, trimmed and given their wire defaults.
	// JSON encoding sorts map keys and preserves meaningful accents and casing.
	canonical, err := json.Marshal(args)
	if err != nil {
		return Result{}, failure("invalid_arguments")
	}
	// Each Gateway owns a private cache for its fixed endpoint and credential.
	key := lookupKey{revision: revision, name: name, arguments: string(canonical)}
	result, err := g.cache.lookup(ctx, key, args, ttl, g.Config, fetch)
	g.mu.RLock()
	stillAuthorized := revision == g.revision
	g.mu.RUnlock()
	if err == nil && !stillAuthorized {
		return Result{Lookup: result.Lookup}, failure("tool_unavailable")
	}
	return result, err
}

func sameRegistry(old, next map[string]tool) bool {
	if len(old) != len(next) {
		return false
	}
	for name, tool := range old {
		other, ok := next[name]
		if !ok || tool.voice != other.voice || tool.standard != other.standard || tool.limit != other.limit ||
			!reflect.DeepEqual(tool.descriptor, other.descriptor) {
			return false
		}
	}
	return true
}

// Called while holding the gateway lock.
func (g *Gateway) resetCache() {
	g.revision++
	g.cache.reset(g.revision)
}

func (g *Gateway) callUpstream(ctx context.Context, name string, args map[string]any, session string, synced int64) (result Result, err error) {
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
	started := time.Now()
	defer func() {
		result.Lookup = &LookupMetrics{UpstreamMS: millis(time.Since(started))}
		if err == nil {
			result.Lookup.RetrievedAt = time.Now().UnixMilli()
		}
	}()
	var raw json.RawMessage
	wireLimit := g.Config.MaxBytes
	if name == roadmapTool || name == courseKnowledgeTool {
		wireLimit = max(wireLimit, knowledgeWireLimit)
	}
	for attempt := 0; attempt < 2; attempt++ {
		raw, _, err = g.client.rpc(ctx, session, "tools/call", map[string]any{"name": name, "arguments": args}, wireLimit)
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
			if g.status.Synced == synced {
				g.status.Discovered, g.status.Tools, g.status.Code = false, 0, ErrorCode(err)
				if errors.Is(err, unauthorized) {
					g.status.Authenticated = false
				}
				g.registry = nil
				g.resetCache()
			}
			g.mu.Unlock()
		}
		return Result{}, err
	}
	return normalizeTool(name, raw, g.Config.Key, g.Config.MaxBytes)
}

func (g *Gateway) Verify(ctx context.Context) error {
	result, err := g.call(ctx, "aau_match_academy_by_goal", map[string]any{"goal_or_interest": "Học kỹ thuật làm bánh cơ bản"}, false)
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
