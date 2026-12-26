package demo

// This bounded SIP user agent is derived from the v0.3 private smoke harness.
// It supports only UDP, IPv4, Digest MD5 and the fixed PCMU lab routes.
import (
	"context"
	"crypto/md5"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	"net"
	"regexp"
	"strconv"
	"strings"
	"time"
)

const crlf = "\r\n"

type message struct {
	line, body string
	headers    map[string]string
}

func parseMessage(data []byte) message {
	header, body, _ := strings.Cut(string(data), crlf+crlf)
	lines := strings.Split(header, crlf)
	m := message{line: lines[0], body: body, headers: map[string]string{}}
	for _, line := range lines[1:] {
		k, v, ok := strings.Cut(line, ":")
		if ok {
			m.headers[strings.ToLower(k)] = strings.TrimSpace(v)
		}
	}
	return m
}

func (m message) code() int {
	if !strings.HasPrefix(m.line, "SIP/2.0 ") {
		return 0
	}
	parts := strings.Fields(m.line)
	if len(parts) < 2 {
		return 0
	}
	result, _ := strconv.Atoi(parts[1])
	return result
}
func (m message) method(name string) bool { return strings.HasPrefix(m.line, name+" ") }
func encode(lines []string, body string) []byte {
	if body != "" {
		lines = append(lines, "Content-Type: application/sdp")
	}
	return []byte(strings.Join(lines, crlf) + crlf + fmt.Sprintf("Content-Length: %d", len(body)) + crlf + crlf + body)
}

type phone struct {
	user, key  string
	sip, rtp   *net.UDPConn
	server     *net.UDPAddr
	registered bool
}

func randomID() string {
	var b [16]byte
	rand.Read(b[:])
	return hex.EncodeToString(b[:])
}

func openPhone(server *net.UDPAddr, user, seed string) (*phone, error) {
	sip, err := net.DialUDP("udp4", nil, server)
	if err != nil {
		return nil, err
	}
	rtp, err := net.ListenUDP("udp4", &net.UDPAddr{IP: sip.LocalAddr().(*net.UDPAddr).IP})
	if err != nil {
		sip.Close()
		return nil, err
	}
	key := fmt.Sprintf("%x", sha256.Sum256([]byte(seed+":"+user)))
	return &phone{user: user, key: key, sip: sip, rtp: rtp, server: server}, nil
}

func (p *phone) close() {
	if p == nil {
		return
	}
	if p.registered {
		ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
		_ = p.register(ctx, 0)
		cancel()
	}
	p.sip.Close()
	p.rtp.Close()
}

func (p *phone) contact() string  { return "<sip:" + p.user + "@" + p.sip.LocalAddr().String() + ">" }
func (p *phone) identity() string { return "<sip:" + p.user + "@" + p.server.String() + ">" }
func (p *phone) sdp() string {
	addr := p.rtp.LocalAddr().(*net.UDPAddr)
	return fmt.Sprintf("v=0\r\no=- 1 1 IN IP4 %s\r\ns=Local test\r\nc=IN IP4 %s\r\nt=0 0\r\nm=audio %d RTP/AVP 0\r\na=rtpmap:0 PCMU/8000\r\na=sendrecv\r\n", addr.IP, addr.IP, addr.Port)
}

type request struct {
	method, uri, from, to, id string
	seq                       int
	branch                    string
	headers                   []string
	body                      string
}

func (p *phone) send(r request) error {
	lines := []string{r.method + " " + r.uri + " SIP/2.0",
		"Via: SIP/2.0/UDP " + p.sip.LocalAddr().String() + ";rport;branch=z9hG4bK" + r.branch,
		"Max-Forwards: 70", "From: " + r.from, "To: " + r.to, "Call-ID: " + r.id,
		fmt.Sprintf("CSeq: %d %s", r.seq, r.method), "Contact: " + p.contact()}
	_, err := p.sip.Write(encode(append(lines, r.headers...), r.body))
	return err
}
func (p *phone) respond(m message, status, tag, body string) error {
	to := m.headers["to"]
	if tag != "" && !strings.Contains(to, ";tag=") {
		to += ";tag=" + tag
	}
	_, err := p.sip.Write(encode([]string{"SIP/2.0 " + status, "Via: " + m.headers["via"],
		"From: " + m.headers["from"], "To: " + to, "Call-ID: " + m.headers["call-id"], "CSeq: " + m.headers["cseq"],
		"Contact: " + p.contact()}, body))
	return err
}
func (p *phone) read(ctx context.Context) (message, error) {
	var data [8192]byte
	for ctx.Err() == nil {
		p.sip.SetReadDeadline(time.Now().Add(150 * time.Millisecond))
		n, err := p.sip.Read(data[:])
		if err == nil {
			return parseMessage(data[:n]), nil
		}
		var timeout net.Error
		if !errors.As(err, &timeout) || !timeout.Timeout() {
			return message{}, err
		}
	}
	return message{}, ctx.Err()
}
func (p *phone) response(ctx context.Context, r request, minCode int) (message, error) {
	for {
		m, err := p.read(ctx)
		if err != nil {
			return m, err
		}
		if m.headers["call-id"] == r.id && m.headers["cseq"] == fmt.Sprintf("%d %s", r.seq, r.method) && m.code() >= minCode {
			return m, nil
		}
	}
}

var sipFields = regexp.MustCompile("(\\w+)=\"([^\"]*)\"")

func (p *phone) authorization(m message, r request) (string, error) {
	vals := map[string]string{}
	for _, a := range sipFields.FindAllStringSubmatch(m.headers["www-authenticate"], -1) {
		vals[a[1]] = a[2]
	}
	realm, nonce := vals["realm"], vals["nonce"]
	if realm == "" || nonce == "" || !strings.Contains(vals["qop"], "auth") {
		return "", errors.New("unsupported SIP authentication challenge")
	}
	cnonce := randomID()
	hash := func(s string) string { return fmt.Sprintf("%x", md5.Sum([]byte(s))) }
	result := hash(hash(p.user+":"+realm+":"+p.key) + ":" + nonce + ":00000001:" + cnonce + ":auth:" + hash(r.method+":"+r.uri))
	return fmt.Sprintf(`Authorization: Digest username="%s", realm="%s", nonce="%s", uri="%s", response="%s", algorithm=MD5, qop=auth, nc=00000001, cnonce="%s"`,
		p.user, realm, nonce, r.uri, result, cnonce), nil
}
func (p *phone) register(ctx context.Context, expires int) error {
	ctx, cancel := context.WithTimeout(ctx, 5*time.Second)
	defer cancel()
	r := request{method: "REGISTER", uri: "sip:" + p.server.String(), from: p.identity() + ";tag=" + randomID(), to: p.identity(), id: randomID(), seq: 1, branch: randomID(),
		headers: []string{fmt.Sprintf("Expires: %d", expires)}}
	if err := p.send(r); err != nil {
		return err
	}
	m, err := p.response(ctx, r, 200)
	if err != nil {
		return err
	}
	if m.code() != 401 {
		return fmt.Errorf("unexpected SIP REGISTER response %d", m.code())
	}
	auth, err := p.authorization(m, r)
	if err != nil {
		return err
	}
	r.seq, r.branch = 2, randomID()
	r.headers = append(r.headers, auth)
	if err = p.send(r); err != nil {
		return err
	}
	m, err = p.response(ctx, r, 200)
	if err != nil {
		return err
	}
	if m.code() != 200 {
		return fmt.Errorf("SIP registration rejected (%d)", m.code())
	}
	p.registered = expires != 0
	return nil
}

var addressPattern = regexp.MustCompile(`(?m)^c=IN IP4 ([0-9.]+)\r?$`)
var portPattern = regexp.MustCompile(`(?m)^m=audio ([0-9]+) RTP/AVP 0(?:\s|\r|$)`)

func (p *phone) media(body string) (*net.UDPAddr, error) {
	addr, port := addressPattern.FindStringSubmatch(body), portPattern.FindStringSubmatch(body)
	if len(addr) != 2 || len(port) != 2 {
		return nil, errors.New("Asterisk did not offer PCMU RTP")
	}
	ip := net.ParseIP(addr[1])
	// Never send media to a destination other than the configured lab Asterisk.
	if !ip.Equal(p.server.IP) {
		return nil, errors.New("Asterisk advertised a non-lab RTP address")
	}
	n, _ := strconv.Atoi(port[1])
	if n < 1024 || n > 65535 {
		return nil, errors.New("invalid Asterisk RTP port")
	}
	return &net.UDPAddr{IP: ip, Port: n}, nil
}

type dialog struct {
	p          *phone
	invite     request
	target, to string
	remote     *net.UDPAddr
}

func (p *phone) dial(ctx context.Context, destination, runID string) (dialog, error) {
	ctx, cancel := context.WithTimeout(ctx, 12*time.Second)
	defer cancel()
	uri := "sip:" + destination + "@" + p.server.String()
	r := request{method: "INVITE", uri: uri, from: p.identity() + ";tag=" + randomID(), to: "<" + uri + ">",
		id: randomID(), seq: 1, branch: randomID(), headers: []string{"X-Demo-Run: " + runID}, body: p.sdp()}
	if err := p.send(r); err != nil {
		return dialog{}, err
	}
	m, err := p.response(ctx, r, 200)
	if err != nil {
		return dialog{}, err
	}
	if m.code() != 401 {
		return dialog{}, fmt.Errorf("unexpected SIP INVITE response %d", m.code())
	}
	ack := r
	ack.method, ack.to, ack.body, ack.headers = "ACK", m.headers["to"], "", nil
	if err = p.send(ack); err != nil {
		return dialog{}, err
	}
	auth, err := p.authorization(m, r)
	if err != nil {
		return dialog{}, err
	}
	r.seq, r.branch = 2, randomID()
	r.headers = append(r.headers, auth)
	if err = p.send(r); err != nil {
		return dialog{}, err
	}
	m, err = p.response(ctx, r, 200)
	if err != nil {
		p.cancelInvite(r)
		return dialog{}, err
	}
	ack = r
	ack.method, ack.to, ack.body, ack.headers = "ACK", m.headers["to"], "", nil
	if m.code() != 200 {
		_ = p.send(ack)
		return dialog{}, fmt.Errorf("Asterisk declined demo call (%d)", m.code())
	}
	ack.uri, ack.branch = strings.Trim(m.headers["contact"], "<>"), randomID()
	if err = p.send(ack); err != nil {
		return dialog{}, err
	}
	d := dialog{p: p, invite: r, target: ack.uri, to: ack.to}
	d.remote, err = p.media(m.body)
	if err != nil {
		d.hangup()
		return dialog{}, err
	}
	return d, nil
}

func (p *phone) cancelInvite(invite request) {
	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
	defer cancel()
	r := invite
	r.method, r.body, r.headers = "CANCEL", "", nil
	_ = p.send(r)
	m, err := p.response(ctx, invite, 200)
	if err != nil {
		return
	}
	ack := invite
	ack.method, ack.to, ack.body, ack.headers = "ACK", m.headers["to"], "", nil
	if m.code() == 200 {
		ack.uri, ack.branch = strings.Trim(m.headers["contact"], "<>"), randomID()
	}
	_ = p.send(ack)
	if m.code() == 200 {
		dialog{p: p, invite: invite, target: ack.uri, to: ack.to}.hangup()
	}
}

func (d dialog) hangup() {
	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
	defer cancel()
	r := d.invite
	r.method, r.uri, r.to, r.seq, r.branch, r.headers, r.body = "BYE", d.target, d.to, r.seq+1, randomID(), nil, ""
	if d.p.send(r) == nil {
		_, _ = d.p.response(ctx, r, 200)
	}
}

func (p *phone) answer(ctx context.Context) (dialog, error) {
	ctx, cancel := context.WithTimeout(ctx, 10*time.Second)
	defer cancel()
	var incoming message
	for {
		m, err := p.read(ctx)
		if err != nil {
			return dialog{}, err
		}
		if m.method("INVITE") {
			incoming = m
			break
		}
	}
	remote, err := p.media(incoming.body)
	if err != nil {
		return dialog{}, err
	}
	tag := randomID()
	if err = p.respond(incoming, "200 OK", tag, p.sdp()); err != nil {
		return dialog{}, err
	}
	r := request{id: incoming.headers["call-id"], from: incoming.headers["to"] + ";tag=" + tag,
		to: incoming.headers["from"], seq: 1}
	d := dialog{p: p, invite: r, remote: remote, target: strings.Trim(incoming.headers["contact"], "<>"), to: r.to}
	for {
		m, err := p.read(ctx)
		if err != nil {
			d.hangup()
			return dialog{}, err
		}
		if m.headers["call-id"] == r.id && m.method("ACK") {
			return d, nil
		}
		if m.headers["call-id"] == r.id && m.method("BYE") {
			_ = p.respond(m, "200 OK", "", "")
			return dialog{}, errors.New("Asterisk ended the call before media")
		}
	}
}
