package aau

import (
	"bytes"
	"context"
	"encoding/json"
	"sync"
	"time"
)

type LookupMetrics struct {
	Cache       string  `json:"cache"`
	CacheMS     float64 `json:"cache_ms"`
	AgeMS       float64 `json:"cache_age_ms"`
	UpstreamMS  float64 `json:"upstream_ms"`
	RetrievedAt int64   `json:"retrieved_at_ms,omitempty"`
	FreshUntil  int64   `json:"fresh_until_ms,omitempty"`
}

type lookupKey struct {
	revision        uint64
	name, arguments string
}

type cachedLookup struct {
	content     []byte
	stored      time.Time
	expires     time.Time
	retrievedAt int64
}

type lookupFlight struct {
	done    chan struct{}
	cancel  context.CancelFunc
	waiters int
	result  Result
	err     error
}

type lookupCache struct {
	mu       sync.Mutex
	revision uint64
	entries  map[lookupKey]cachedLookup
	flights  map[lookupKey]*lookupFlight
}

func (c Config) cacheTTL(name string) time.Duration {
	switch name {
	case "aau_match_academy_by_goal", "aau_list_programs_by_academy",
		"aau_query_course_knowledge", "aau_discover_courses_by_topic",
		"aau_query_structural_knowledge", "aau_query_consult_playbooks":
		return c.ReferenceTTL
	case "aau_get_program_roadmap_and_levels":
		return c.RoadmapTTL
	case "aau_lookup_tuition":
		return c.TuitionTTL
	default:
		return 0
	}
}

func millis(d time.Duration) float64 { return float64(d.Microseconds()) / 1000 }

func (c *lookupCache) reset(revision uint64) {
	c.mu.Lock()
	defer c.mu.Unlock()
	c.revision = revision
	clear(c.entries)
	for _, flight := range c.flights {
		flight.cancel()
	}
	clear(c.flights)
}

func (c *lookupCache) lookup(ctx context.Context, key lookupKey, args map[string]any, ttl time.Duration, cfg Config,
	fetch func(context.Context) (Result, error)) (Result, error) {
	start := time.Now()
	c.mu.Lock()
	if ctx.Err() != nil || key.revision != c.revision {
		c.mu.Unlock()
		if ctx.Err() != nil {
			return Result{}, ctx.Err()
		}
		return Result{}, failure("tool_unavailable")
	}
	if entry, ok := c.entries[key]; ok {
		now := time.Now()
		if now.Before(entry.expires) {
			c.mu.Unlock()
			var content any
			decoder := json.NewDecoder(bytes.NewReader(entry.content))
			decoder.UseNumber()
			if err := decoder.Decode(&content); err != nil {
				return Result{}, protocolError
			}
			return Result{Content: content, Lookup: &LookupMetrics{Cache: "hit", CacheMS: millis(time.Since(start)),
				AgeMS: millis(now.Sub(time.UnixMilli(entry.retrievedAt))), RetrievedAt: entry.retrievedAt, FreshUntil: entry.expires.UnixMilli()}}, nil
		}
		delete(c.entries, key)
	}
	flight, shared := c.flights[key]
	if !shared {
		// Match the existing upstream concurrency limit. Joining a flight never
		// consumes an additional provider slot.
		if len(c.flights) >= providerSlots {
			c.mu.Unlock()
			return Result{Lookup: &LookupMetrics{Cache: "miss", CacheMS: millis(time.Since(start))}}, failure("gateway_busy")
		}
		if c.flights == nil {
			c.flights = make(map[lookupKey]*lookupFlight)
		}
		worker, cancel := context.WithTimeout(context.WithoutCancel(ctx), cfg.Tool)
		flight = &lookupFlight{done: make(chan struct{}), cancel: cancel}
		c.flights[key] = flight
		go func() {
			defer cancel()
			result, err := fetch(worker)
			c.finish(key, args, flight, ttl, cfg, result, err)
		}()
	}
	flight.waiters++
	c.mu.Unlock()

	metrics := LookupMetrics{Cache: "miss", CacheMS: millis(time.Since(start))}
	if shared {
		metrics.Cache = "shared"
	}
	select {
	case <-ctx.Done():
		c.mu.Lock()
		flight.waiters--
		if flight.waiters == 0 {
			if c.flights[key] == flight {
				delete(c.flights, key)
			}
			flight.cancel()
		}
		c.mu.Unlock()
		return Result{Lookup: &metrics}, ctx.Err()
	case <-flight.done:
		result := flight.result
		if observed := result.Lookup; observed != nil {
			metrics.UpstreamMS, metrics.RetrievedAt, metrics.FreshUntil = observed.UpstreamMS, observed.RetrievedAt, observed.FreshUntil
		}
		if ctx.Err() != nil {
			return Result{Lookup: &metrics}, ctx.Err()
		}
		result.Lookup = &metrics
		return result, flight.err
	}
}

func (c *lookupCache) finish(key lookupKey, args map[string]any, flight *lookupFlight, ttl time.Duration, cfg Config,
	result Result, err error) {
	var packed []byte
	if err == nil && cacheableResult(key.name, args, result.Content) {
		packed, _ = json.Marshal(result.Content)
	}
	now := time.Now()
	c.mu.Lock()
	defer c.mu.Unlock()
	if key.revision != c.revision && err == nil {
		result.Content, err = nil, failure("tool_unavailable")
	}
	if c.flights[key] == flight {
		delete(c.flights, key)
		if err == nil && len(packed) > 0 && len(packed) <= cfg.MaxBytes {
			if result.Lookup == nil {
				result.Lookup = &LookupMetrics{RetrievedAt: now.UnixMilli()}
			}
			retrieved := time.UnixMilli(result.Lookup.RetrievedAt)
			expires := retrieved.Add(ttl)
			if now.Before(expires) {
				result.Lookup.FreshUntil = expires.UnixMilli()
				c.put(key, cachedLookup{packed, now, expires, result.Lookup.RetrievedAt}, cfg.CacheEntries, now)
			}
		}
	}
	flight.result, flight.err = result, err
	close(flight.done)
}

func (c *lookupCache) put(key lookupKey, entry cachedLookup, limit int, now time.Time) {
	var oldest lookupKey
	var oldestAt time.Time
	for k, v := range c.entries {
		if !now.Before(v.expires) {
			delete(c.entries, k)
		} else if oldestAt.IsZero() || v.stored.Before(oldestAt) {
			oldest, oldestAt = k, v.stored
		}
	}
	if len(c.entries) >= limit {
		delete(c.entries, oldest)
	}
	if c.entries == nil {
		c.entries = make(map[lookupKey]cachedLookup)
	}
	c.entries[key] = entry
}
