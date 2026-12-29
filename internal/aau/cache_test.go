package aau

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"sync/atomic"
	"testing"
	"time"
)

const positiveAcademy = `{"structuredContent":{"status":"ok","matched_academy":{"name":"Học viện Pha chế","is_active":true},"attribution":{"source":"AAU fixture","timestamp":"original"}}}`

func cachedFixture(t *testing.T, reply func(http.ResponseWriter, *http.Request, uint64)) *Gateway {
	t.Helper()
	g := fixtureGateway(t, func(w http.ResponseWriter, r *http.Request, method string, id uint64) {
		if !fixtureDiscovery(w, method, id) && method == "tools/call" {
			reply(w, r, id)
		}
	})
	g.Config.CacheEntries = 2
	g.Config.ReferenceTTL = time.Minute
	if status := g.Refresh(context.Background()); !status.Discovered {
		t.Fatal(status.Code)
	}
	return g
}

func TestCacheIdentityExpiryAndAuthorizationScope(t *testing.T) {
	var requests atomic.Int32
	g := cachedFixture(t, func(w http.ResponseWriter, _ *http.Request, id uint64) {
		requests.Add(1)
		fixtureRPC(w, id, positiveAcademy)
	})
	call := func(gw *Gateway, goal, expected string) Result {
		t.Helper()
		result, err := gw.Call(context.Background(), publicTool, map[string]any{"goal_or_interest": goal})
		if err != nil || result.Lookup == nil || result.Lookup.Cache != expected {
			t.Fatalf("lookup outcome: %+v, %v", result.Lookup, err)
		}
		return result
	}
	first := call(g, " Pha chế ", "miss")
	first.Content.(map[string]any)["attribution"] = nil
	hit := call(g, "Pha chế", "hit")
	if hit.Lookup.RetrievedAt != first.Lookup.RetrievedAt || hit.Lookup.FreshUntil != first.Lookup.FreshUntil ||
		hit.Lookup.UpstreamMS != 0 || hit.Content.(map[string]any)["attribution"].(map[string]any)["timestamp"] != "original" {
		t.Fatal("cache rewrote retrieval metrics or source attribution")
	}
	call(g, "Pha che", "miss")
	if requests.Load() != 2 {
		t.Fatal("canonical arguments conflated different inputs")
	}
	g.cache.mu.Lock()
	for key, entry := range g.cache.entries {
		entry.expires = time.Now().Add(-time.Millisecond)
		g.cache.entries[key] = entry
	}
	g.cache.mu.Unlock()
	call(g, "Pha chế", "miss")

	other := g.Config
	other.Key = "different-authorization-scope"
	isolated := New(other)
	isolated.Refresh(context.Background())
	if result, err := isolated.Call(context.Background(), publicTool, map[string]any{"goal_or_interest": "Pha chế"}); err == nil || result.Content != nil {
		t.Fatal("a different authorization scope received cached content")
	}
	if requests.Load() != 3 {
		t.Fatal("cache bypassed expiry or authorization")
	}
	if err := g.Verify(context.Background()); err != nil || requests.Load() != 4 {
		t.Fatal("explicit provider verification did not go upstream")
	}
}

func TestCacheCoalescesOnlyWhileACallerStillWaits(t *testing.T) {
	var calls atomic.Int32
	arrived := make(chan struct{})
	release := make(chan struct{})
	g := cachedFixture(t, func(w http.ResponseWriter, r *http.Request, id uint64) {
		if calls.Add(1) == 1 {
			close(arrived)
		}
		select {
		case <-release:
			fixtureRPC(w, id, positiveAcademy)
		case <-r.Context().Done():
		}
	})
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	args := map[string]any{"goal_or_interest": "Pha chế"}
	first := make(chan error, 1)
	go func() { _, err := g.Call(ctx, publicTool, args); first <- err }()
	<-arrived
	second := make(chan Result, 1)
	go func() { result, _ := g.Call(context.Background(), publicTool, args); second <- result }()
	deadline := time.Now().Add(300 * time.Millisecond)
	for {
		g.cache.mu.Lock()
		waiters := 0
		for _, flight := range g.cache.flights {
			waiters = flight.waiters
		}
		g.cache.mu.Unlock()
		if waiters == 2 {
			break
		}
		if time.Now().After(deadline) {
			t.Fatal("second request did not join the flight")
		}
		time.Sleep(time.Millisecond)
	}
	cancel()
	if err := <-first; !errors.Is(err, context.Canceled) {
		t.Fatal("cancelled caller did not detach")
	}
	close(release)
	if result := <-second; result.Content == nil || result.Lookup.Cache != "shared" || calls.Load() != 1 {
		t.Fatal("shared lookup did not complete independently")
	}
}

func TestCacheRequiresPositiveToolSpecificEvidence(t *testing.T) {
	for _, item := range []struct {
		tool, args, result string
		eligible           bool
	}{
		{"aau_discover_courses_by_topic", `{"topic":"Cà phê"}`,
			`{"status":"ok","topic":"Cà phê","candidates":[{"course":"Cà phê căn bản"}]}`, true},
		{"aau_discover_courses_by_topic", `{"topic":"Cà phê"}`,
			`{"status":"ok","topic":"Cà phê","candidates":[{"hint":"query echo"}]}`, false},
		{"aau_lookup_tuition", `{"course_name":"Khóa A"}`,
			`{"status":"ok","course_name":"Khóa A","primary_fee_spoken":"10 triệu đồng","pricing_type":"single_package","attribution":{"verified":true}}`, true},
		{"aau_lookup_tuition", `{"course_name":"Khóa B"}`,
			`{"status":"ok","course_name":"Khóa A","primary_fee_spoken":"10 triệu đồng","pricing_type":"single_package","attribution":{"verified":true}}`, false},
		{"aau_lookup_tuition", `{"course_name":"Khóa A"}`,
			`{"status":"ok","course_name":"Khóa A","primary_fee_spoken":"10 triệu đồng","pricing_type":"single_package"}`, false},
		{"aau_get_program_roadmap_and_levels", `{"course_name_or_code":"Khóa A"}`,
			`{"status":"ok","course_name":"Khóa A","pricing_type":"sequential_roadmap","attribution":{"verified":true},"is_sequential_roadmap":true,"roadmap_stages":[{"stage_order":2,"stage_name":"Cơ bản"},{"stage_order":1,"stage_name":"Nâng cao"}]}`, false},
		{"aau_lookup_admissions", `{"course_name":"Khóa A"}`, `{"status":"ok","course_name":"Khóa A"}`, false},
	} {
		result, err := normalizeTool("", json.RawMessage(`{"structuredContent":`+item.result+`}`), "", 4096)
		var args map[string]any
		if json.Unmarshal([]byte(item.args), &args) != nil || err != nil {
			t.Fatalf("invalid fixture: %v", err)
		}
		if cacheableResult(item.tool, args, result.Content) != item.eligible {
			t.Errorf("unexpected cache eligibility for %s %s", item.tool, item.args)
		}
	}
}

func TestGatewayDoesNotStoreErrorsOrIncompleteSuccess(t *testing.T) {
	var calls atomic.Int32
	g := cachedFixture(t, func(w http.ResponseWriter, _ *http.Request, id uint64) {
		switch calls.Add(1) {
		case 1:
			fixtureRPC(w, id, `{"isError":true}`)
		case 2:
			fixtureRPC(w, id, `{"structuredContent":{"status":"ok","query":"Pha chế"}}`)
		default:
			fixtureRPC(w, id, positiveAcademy)
		}
	})
	args := map[string]any{"goal_or_interest": "Pha chế"}
	for _, expected := range []string{"miss", "miss", "miss", "hit"} {
		result, _ := g.Call(context.Background(), publicTool, args)
		if result.Lookup == nil || result.Lookup.Cache != expected {
			t.Fatalf("want %s, got %+v", expected, result.Lookup)
		}
	}
	if calls.Load() != 3 {
		t.Fatal("expected only the positive result to be cached")
	}
}

func TestCacheCancelsTheProviderWhenTheLastWaiterLeaves(t *testing.T) {
	var cache lookupCache
	key := lookupKey{name: publicTool, arguments: "fixture"}
	started, stopped := make(chan struct{}), make(chan struct{})
	fetch := func(ctx context.Context) (Result, error) {
		close(started)
		<-ctx.Done()
		close(stopped)
		return Result{}, ctx.Err()
	}
	ctx, cancel := context.WithCancel(context.Background())
	cfg := Config{CacheEntries: 2, MaxBytes: 4096, Tool: time.Second}
	result := make(chan error, 1)
	go func() {
		_, err := cache.lookup(ctx, key, nil, time.Minute, cfg, fetch)
		result <- err
	}()
	<-started
	cancel()
	if !errors.Is(<-result, context.Canceled) {
		t.Fatal("lookup did not return caller cancellation")
	}
	select {
	case <-stopped:
	case <-time.After(250 * time.Millisecond):
		t.Fatal("the last waiter did not cancel the provider")
	}
	cache.mu.Lock()
	defer cache.mu.Unlock()
	if len(cache.entries) != 0 || len(cache.flights) != 0 {
		t.Fatal("cancelled work survived in the cache")
	}
}
