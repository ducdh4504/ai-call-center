package demo

import (
	"context"
	"encoding/binary"
	"errors"
	"net"
	"sync/atomic"
	"time"
)

type media struct {
	d        dialog
	stop     chan struct{}
	done     chan struct{}
	rx       atomic.Int64
	first    atomic.Int64
	armed    atomic.Bool
	sequence uint16
	stamp    uint32
	ssrc     uint32
}

func startMedia(d dialog) *media {
	m := &media{d: d, stop: make(chan struct{}), done: make(chan struct{}), ssrc: uint32(time.Now().UnixNano())}
	go m.receive()
	return m
}
func (m *media) close() { close(m.stop); <-m.done }
func (m *media) arm() {
	m.first.Store(0)
	m.armed.Store(true)
}
func (m *media) receive() {
	defer close(m.done)
	var packet [2048]byte
	for {
		select {
		case <-m.stop:
			return
		default:
		}
		m.d.p.rtp.SetReadDeadline(time.Now().Add(120 * time.Millisecond))
		n, from, err := m.d.p.rtp.ReadFromUDP(packet[:])
		if err != nil {
			var timed net.Error
			if errors.As(err, &timed) && timed.Timeout() {
				continue
			}
			return
		}
		if !from.IP.Equal(m.d.remote.IP) || from.Port != m.d.remote.Port ||
			n < 172 || packet[0] != 0x80 || packet[1]&127 != 0 {
			continue
		}
		energy := 0
		for _, sample := range packet[12:n] {
			if sample != 0xff && sample != 0x7f && sample != 0xfe && sample != 0x7e {
				energy++
			}
		}
		if energy > 32 {
			m.rx.Add(1)
			if m.armed.Load() {
				m.first.CompareAndSwap(0, time.Now().UnixNano())
			}
		}
	}
}

func (m *media) send(payload []byte) error {
	var packet [172]byte
	packet[0] = 0x80
	binary.BigEndian.PutUint16(packet[2:], m.sequence)
	binary.BigEndian.PutUint32(packet[4:], m.stamp)
	binary.BigEndian.PutUint32(packet[8:], m.ssrc)
	m.sequence++
	m.stamp += 160
	for i := 12; i < len(packet); i++ {
		packet[i] = 0xff
	}
	copy(packet[12:], payload)
	_, err := m.d.p.rtp.WriteToUDP(packet[:], m.d.remote)
	return err
}

func (m *media) transmit(ctx context.Context, samples []byte) error {
	timer := time.NewTicker(20 * time.Millisecond)
	defer timer.Stop()
	for pos := 0; pos < len(samples); pos += 160 {
		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-timer.C:
		}
		if err := m.send(samples[pos:min(pos+160, len(samples))]); err != nil {
			return err
		}
	}
	return nil
}

func (m *media) listen(ctx context.Context, timeout time.Duration, check func() (bool, error)) error {
	if timeout <= 0 {
		timeout = 120 * time.Second
	}
	ctx, cancel := context.WithTimeout(ctx, timeout)
	defer cancel()
	frame := time.NewTicker(20 * time.Millisecond)
	defer frame.Stop()
	progress := time.NewTicker(175 * time.Millisecond)
	defer progress.Stop()
	for {
		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-frame.C:
			if err := m.send(nil); err != nil {
				return err
			}
		case <-progress.C:
			done, err := check()
			if err != nil {
				return err
			}
			if done {
				return nil
			}
		}
	}
}
