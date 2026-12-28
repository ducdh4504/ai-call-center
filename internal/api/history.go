package api

import (
	"errors"
	"net/http"
	"net/url"
	"regexp"
	"slices"
	"strconv"
	"time"

	"ai-call-center/internal/storage"
	"ai-call-center/internal/telephony"
)

var searchID = regexp.MustCompile("^[a-zA-Z0-9.-]{1,80}$")
var historyModel = regexp.MustCompile("^[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,127}$")

func parsePage(q url.Values) (storage.HistoryFilter, error) {
	f := storage.HistoryFilter{Page: 1, Size: 10}
	var err error
	if q.Has("page") {
		f.Page, err = strconv.Atoi(q.Get("page"))
		if err != nil || f.Page < 1 || f.Page > 100000 {
			return f, errors.New("invalid page")
		}
	}
	if q.Has("page_size") {
		f.Size, err = strconv.Atoi(q.Get("page_size"))
		if err != nil || !slices.Contains([]int{5, 10, 20, 50, 100}, f.Size) {
			return f, errors.New("invalid page size")
		}
	}
	return f, nil
}

func parseHistory(q url.Values) (storage.HistoryFilter, error) {
	f, err := parsePage(q)
	if err != nil {
		return f, err
	}
	f.Type, f.Status, f.Caller, f.Callee, f.Model, f.Query = q.Get("type"), q.Get("status"), q.Get("caller"), q.Get("callee"), q.Get("model"), q.Get("q")
	if !slices.Contains([]string{"", "human", "ai", "upload", "demo"}, f.Type) ||
		!slices.Contains([]string{"", storage.Pending, storage.Processing, storage.Completed, storage.Failed, storage.NotConfigured}, f.Status) ||
		!validHistoryExtension(f.Caller) || !validHistoryExtension(f.Callee) ||
		(f.Model != "" && !historyModel.MatchString(f.Model)) || (f.Query != "" && !searchID.MatchString(f.Query)) {
		return f, errors.New("invalid history filter")
	}
	for key, destination := range map[string]*int64{"from": &f.From, "to": &f.Before} {
		if !q.Has(key) {
			continue
		}
		date, err := time.Parse(time.DateOnly, q.Get(key))
		if err != nil || date.Year() < 2000 || date.Year() > 2200 {
			return f, errors.New("invalid date filter")
		}
		if key == "to" {
			date = date.AddDate(0, 0, 1)
		}
		*destination = date.Unix()
	}
	if f.Before > 0 && f.From >= f.Before {
		return f, errors.New("invalid date range")
	}
	return f, nil
}

func validHistoryExtension(extension string) bool {
	return extension == "" || extension == "7000" ||
		telephony.IsHumanExtension(extension) || telephony.IsDemoExtension(extension)
}

func (s *Server) pageCalls(w http.ResponseWriter, r *http.Request) {
	f, err := parseHistory(r.URL.Query())
	if err != nil {
		fail(w, 400, err.Error())
		return
	}
	page, err := s.Pipeline.Store.CallPage(r.Context(), f)
	if err != nil {
		databaseError(w, err)
		return
	}
	jsonResponse(w, 200, page)
}

func (s *Server) pageAgent(w http.ResponseWriter, r *http.Request) {
	f, err := parseHistory(r.URL.Query())
	if err != nil {
		fail(w, 400, err.Error())
		return
	}
	page, err := s.Pipeline.Store.AgentPage(r.Context(), f)
	if err != nil {
		databaseError(w, err)
		return
	}
	jsonResponse(w, 200, page)
}

func (s *Server) pageEvents(w http.ResponseWriter, r *http.Request) {
	call, ok := s.agentCall(w, r)
	if !ok {
		return
	}
	f, err := parsePage(r.URL.Query())
	stage := r.URL.Query().Get("stage")
	if err != nil || stage != "" && !slices.Contains(stages, stage) {
		fail(w, 400, "invalid diagnostic page or stage")
		return
	}
	page, err := s.Pipeline.Store.EventPage(r.Context(), call.ID, stage, f)
	if err != nil {
		databaseError(w, err)
		return
	}
	jsonResponse(w, 200, page)
}
