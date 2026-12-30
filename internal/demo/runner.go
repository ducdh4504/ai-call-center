package demo

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"net"
	"os"
	"regexp"
	"strings"
	"sync"
	"time"
	"unicode"
	"unicode/utf8"

	"ai-call-center/internal/storage"
)

type Scenario struct {
	ID       string   `json:"id"`
	Label    string   `json:"label"`
	Messages []string `json:"messages"`
}

var scenarios = []Scenario{
	{"single", "Một lượt", []string{"Xin chào, bạn có thể giới thiệu ngắn gọn về mình không?"}},
	{"memory", "Ba lượt ghi nhớ", []string{"Xin chào. Tôi tên là Minh, hãy nhớ tên của tôi.", "Tôi thích màu xanh. Bạn hãy nhớ màu yêu thích của tôi.", "Bạn có thể nhắc lại tên tôi và màu tôi thích không?"}},
	{"custom", "Custom", nil},
}

func Scenarios() []Scenario { return scenarios }

var runIDPattern = regexp.MustCompile("^[0-9a-f]{32}$")

func ValidRunID(id string) bool { return runIDPattern.MatchString(id) }

func ValidText(value string, limit int) bool {
	if !utf8.ValidString(value) || strings.TrimSpace(value) == "" || utf8.RuneCountInString(value) > limit {
		return false
	}
	for _, r := range value {
		if unicode.IsControl(r) {
			return false
		}
	}
	return true
}

func input(kind, scenario string, messages []string) ([]string, error) {
	if kind == "sip" {
		if len(messages) != 0 || scenario != "" {
			return nil, errors.New("the SIP test uses a fixed synthetic scenario")
		}
		return []string{"Xin chào. Đây là lượt kiểm tra âm thanh từ máy một.", "Tôi nghe rõ. Đây là lượt kiểm tra âm thanh từ máy hai."}, nil
	}
	if kind != "ai" {
		return nil, errors.New("invalid demo kind")
	}
	found := false
	for _, s := range scenarios {
		if s.ID != scenario {
			continue
		}
		found = true
		if s.ID != "custom" && len(messages) == 0 {
			messages = s.Messages
		}
		break
	}
	if !found || len(messages) == 0 || len(messages) > 10 ||
		(scenario == "single" && len(messages) != 1) || (scenario == "memory" && len(messages) != 3) {
		return nil, errors.New("invalid demo scenario or number of turns")
	}
	for _, message := range messages {
		if !ValidText(message, 140) {
			return nil, errors.New("each turn must be between 1 and 140 characters of speech text")
		}
	}
	return messages, nil
}

type Runner struct {
	Store           *storage.Store
	Root            *os.Root
	Providers       *Providers
	Enabled         bool
	Address, Secret string
	Timeout         time.Duration
	PlaybackTimeout time.Duration
	rootContext     context.Context
	mu              sync.Mutex
	active          string
	cancel          context.CancelFunc
	worker          sync.WaitGroup
}

func (r *Runner) Init(ctx context.Context) { r.rootContext = ctx }
func (r *Runner) Wait()                    { r.worker.Wait() }

func (r *Runner) Start(ctx context.Context, key, kind, scenario string, messages []string) (storage.DemoRun, error) {
	if !r.Enabled {
		return storage.DemoRun{}, errors.New("Demo Lab is disabled")
	}
	if len(r.Secret) < 16 {
		return storage.DemoRun{}, errors.New("Demo Lab credentials are not configured")
	}
	messages, err := input(kind, scenario, messages)
	if err != nil {
		return storage.DemoRun{}, err
	}
	r.mu.Lock()
	defer r.mu.Unlock()
	if r.rootContext.Err() != nil {
		return storage.DemoRun{}, errors.New("application is shutting down")
	}
	profiles, err := r.Providers.VoiceProfiles(ctx, r.Store)
	if err != nil {
		return storage.DemoRun{}, errors.New("could not load the demo caller voice profile")
	}
	d, created, err := r.Store.CreateDemo(ctx, storage.DemoRun{ID: randomID(), Key: key, Kind: kind, Scenario: scenario, Messages: messages})
	if err != nil || !created {
		return d, err
	}
	runContext, cancel := context.WithTimeout(r.rootContext, r.Timeout)
	r.active, r.cancel = d.ID, cancel
	r.worker.Go(func() { r.run(runContext, d, profiles.Customer) })
	return d, nil
}
func (r *Runner) Cancel(id string) bool {
	r.mu.Lock()
	defer r.mu.Unlock()
	if id != r.active {
		return false
	}
	r.cancel()
	return true
}

type Evidence struct {
	ConfiguredVoice   string     `json:"configured_voice,omitempty"`
	RequestedVoice    string     `json:"requested_voice,omitempty"`
	TTSOutcome        string     `json:"tts_outcome,omitempty"`
	TTSHTTPStatus     int        `json:"tts_http_status,omitempty"`
	RTP1001           int64      `json:"caller_rtp_frames"`
	RTP9102           int64      `json:"receiver_rtp_frames,omitempty"`
	RTPReplies        []int64    `json:"reply_rtp_frames,omitempty"`
	ResponseReceiveMS []*float64 `json:"caller_tx_end_to_rtp_receive_ms,omitempty"`
	PostCall          string     `json:"post_call_status,omitempty"`
}

func (r *Runner) save(d storage.DemoRun) {
	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
	defer cancel()
	if err := r.Store.UpdateDemo(ctx, d); err != nil {
		log.Printf("could not store demo progress for %s", d.ID)
	}
}
func (r *Runner) run(ctx context.Context, d storage.DemoRun, voice string) {
	evidence := Evidence{ConfiguredVoice: voice}
	err := r.execute(ctx, &d, &evidence)
	if d.CallID == "" {
		d.CallID = r.link(d.ID)
	}
	lastStage := d.Stage
	switch {
	case r.rootContext.Err() != nil:
		d.Status, d.Error = "INTERRUPTED", "Application shutdown interrupted the demo."
	case errors.Is(ctx.Err(), context.Canceled):
		d.Status, d.Error = "CANCELLED", "Demo cancelled."
	case errors.Is(ctx.Err(), context.DeadlineExceeded):
		d.Status, d.Error = "FAILED", "Demo exceeded its configured time limit."
	case err != nil:
		d.Status, d.Error = "FAILED", err.Error()
	default:
		d.Status, d.Stage = "COMPLETED", "finished"
	}
	if d.Status != "COMPLETED" {
		d.Stage = lastStage
	}
	d.Ended = time.Now().UnixMilli()
	d.Evidence, _ = json.Marshal(evidence)
	r.mu.Lock()
	defer r.mu.Unlock()
	r.save(d)
	r.cancel()
	r.active, r.cancel = "", nil
}

func (r *Runner) link(id string) string {
	f, err := r.Root.Open("demo-" + id + ".link")
	if err != nil {
		return ""
	}
	defer f.Close()
	info, err := f.Stat()
	if err != nil || !info.Mode().IsRegular() {
		return ""
	}
	data, _ := io.ReadAll(io.LimitReader(f, 82))
	value := strings.TrimSpace(string(data))
	if !storage.ValidID(value) {
		return ""
	}
	return value
}
func (r *Runner) execute(ctx context.Context, d *storage.DemoRun, e *Evidence) error {
	prepared := make([][]byte, 0, len(d.Messages))
	for i, message := range d.Messages {
		d.Turn = i + 1
		r.save(*d)
		e.RequestedVoice = e.ConfiguredVoice
		speech, err := r.Providers.Speak(ctx, message, e.RequestedVoice)
		e.TTSHTTPStatus = speech.Status
		if err != nil {
			e.TTSOutcome = "failed"
			return fmt.Errorf("caller speech preparation: %w", err)
		}
		e.TTSOutcome = "completed"
		prepared = append(prepared, speech.PCMU)
	}
	d.Stage, d.Turn = "registering", 0
	r.save(*d)
	server, err := net.ResolveUDPAddr("udp4", r.Address)
	if err != nil || !server.IP.IsPrivate() {
		return errors.New("lab Asterisk SIP address is unavailable")
	}
	a, err := openPhone(server, "9101", r.Secret)
	if err != nil {
		return errors.New("could not open caller SIP sockets")
	}
	defer a.close()
	if err = a.register(ctx, 60); err != nil {
		return fmt.Errorf("caller registration: %w", err)
	}
	d.Stage = "dialing"
	r.save(*d)
	if d.Kind == "sip" {
		if err = r.internal(ctx, d, a, server, prepared, e); err != nil {
			return err
		}
	} else if err = r.agent(ctx, d, a, prepared, e); err != nil {
		return err
	}
	d.Stage = "finalizing recording"
	r.save(*d)
	closed, cancel := context.WithTimeout(ctx, 15*time.Second)
	defer cancel()
	for closed.Err() == nil {
		if d.CallID == "" {
			d.CallID = r.link(d.ID)
		}
		if d.CallID != "" {
			if _, err = r.Store.Get(closed, d.CallID); err == nil {
				break
			}
		}
		if !pause(closed, 250*time.Millisecond) {
			break
		}
	}
	if closed.Err() != nil {
		return errors.New("finalized recording was not discovered")
	}
	d.Stage = "post-call transcription"
	r.save(*d)
	post, cancelPost := context.WithTimeout(ctx, 50*time.Second)
	defer cancelPost()
	for post.Err() == nil {
		call, err := r.Store.Get(post, d.CallID)
		if err == nil {
			e.PostCall = call.Status
			switch call.Status {
			case storage.Completed:
				return nil
			case storage.Failed, storage.NotConfigured:
				if d.Kind == "ai" {
					return nil
				} // live inference and original recording are already verified
				return errors.New("post-call transcription " + strings.ToLower(call.Status) + ": " + call.Error)
			}
		}
		if !pause(post, 400*time.Millisecond) {
			break
		}
	}
	if d.Kind == "ai" && ctx.Err() == nil {
		return nil
	}
	return errors.New("post-call transcription did not finish before the deadline")
}

func pause(ctx context.Context, delay time.Duration) bool {
	t := time.NewTimer(delay)
	defer t.Stop()
	select {
	case <-ctx.Done():
		return false
	case <-t.C:
		return true
	}
}

func (r *Runner) agent(ctx context.Context, d *storage.DemoRun, a *phone, prepared [][]byte, e *Evidence) error {
	dialog, err := a.dial(ctx, "7000", d.ID)
	if err != nil {
		return err
	}
	defer dialog.hangup()
	m := startMedia(dialog)
	defer m.close()
	start := func(turn int, stage string) {
		d.Turn, d.Stage = turn, stage
		r.save(*d)
	}
	listen := func(turn int, before int64) error {
		return m.listen(ctx, r.PlaybackTimeout, func() (bool, error) {
			if d.CallID == "" {
				d.CallID = r.link(d.ID)
				if d.CallID != "" {
					r.save(*d)
				}
			}
			if d.CallID == "" {
				return false, nil
			}
			state, detail, err := r.Store.PlaybackState(ctx, d.CallID, turn)
			if err != nil {
				return false, err
			}
			switch state {
			case "failed", "interrupted", "empty", "rejected":
				if detail == "" {
					detail = "AVA did not complete a playable response"
				}
				return false, errors.New(detail)
			case "completed":
				return m.rx.Load()-before >= 5, nil
			default:
				return false, nil
			}
		})
	}
	start(0, "receiving greeting")
	if err = listen(0, 0); err != nil {
		return fmt.Errorf("AI greeting: %w", err)
	}
	e.RTPReplies = append(e.RTPReplies, m.rx.Load())
	for i, pcm := range prepared {
		start(i+1, "sending caller speech")
		before := m.rx.Load()
		if err = m.transmit(ctx, pcm); err != nil {
			return err
		}
		transmitEnd := time.Now().UnixNano()
		m.arm()
		start(i+1, "waiting for AI playback")
		if err = listen(i+1, before); err != nil {
			return fmt.Errorf("turn %d: %w", i+1, err)
		}
		e.RTPReplies = append(e.RTPReplies, m.rx.Load()-before)
		var measured *float64
		if t := m.first.Load(); t >= transmitEnd {
			delta := float64(t-transmitEnd) / 1e6
			measured = &delta
		}
		e.ResponseReceiveMS = append(e.ResponseReceiveMS, measured)
		m.armed.Store(false)
		d.Evidence, _ = json.Marshal(e)
		r.save(*d)
	}
	e.RTP1001 = m.rx.Load()
	return nil
}

func (r *Runner) internal(ctx context.Context, d *storage.DemoRun, a *phone, server *net.UDPAddr, prepared [][]byte, e *Evidence) error {
	b, err := openPhone(server, "9102", r.Secret)
	if err != nil {
		return errors.New("could not open receiver SIP sockets")
	}
	defer b.close()
	if err = b.register(ctx, 60); err != nil {
		return fmt.Errorf("receiver registration: %w", err)
	}
	type accepted struct {
		d   dialog
		err error
	}
	answerCtx, cancel := context.WithCancel(ctx)
	defer cancel()
	answer := make(chan accepted, 1)
	go func() { dlg, err := b.answer(answerCtx); answer <- accepted{dlg, err} }()
	out, err := a.dial(ctx, "9102", d.ID)
	if err != nil {
		cancel()
		if result := <-answer; result.err == nil {
			result.d.hangup()
		}
		return err
	}
	result := <-answer
	if result.err != nil {
		out.hangup()
		return result.err
	}
	defer func() {
		closeCtx, closeCancel := context.WithTimeout(context.Background(), 3*time.Second)
		defer closeCancel()
		ack := make(chan struct{})
		go func() {
			defer close(ack)
			for {
				m, err := b.read(closeCtx)
				if err != nil {
					return
				}
				if m.method("BYE") && m.headers["call-id"] == result.d.invite.id {
					_ = b.respond(m, "200 OK", "", "")
					return
				}
			}
		}()
		out.hangup()
		<-ack
	}()
	d.CallID = r.link(d.ID)
	d.Stage = "verifying bidirectional RTP"
	r.save(*d)
	left, right := startMedia(out), startMedia(result.d)
	defer left.close()
	defer right.close()
	// Alternate hands so the preserved mixed WAV contains distinct speech from each endpoint.
	silence := make([]byte, 8000)
	for i := range silence {
		silence[i] = 0xff
	}
	length := len(prepared[0]) + len(prepared[1]) + 2*len(silence)
	one, two := make([]byte, length), make([]byte, length)
	for i := range one {
		one[i], two[i] = 0xff, 0xff
	}
	copy(one[len(silence):], prepared[0])
	copy(two[len(silence)*2+len(prepared[0]):], prepared[1])
	transmitted := make(chan error, 1)
	go func() { transmitted <- right.transmit(ctx, two) }()
	err = left.transmit(ctx, one)
	other := <-transmitted
	if err != nil {
		return err
	}
	if other != nil {
		return other
	}
	e.RTP1001, e.RTP9102 = left.rx.Load(), right.rx.Load()
	if e.RTP1001 < 10 || e.RTP9102 < 10 {
		return errors.New("bidirectional RTP did not contain speech on both legs")
	}
	return nil
}
