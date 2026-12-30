package demo

import (
	"context"
	"errors"
	"net"
	"testing"
	"time"
)

func TestListenPlaybackTimeout(t *testing.T) {
	socket, err := net.ListenUDP("udp4", &net.UDPAddr{IP: net.IPv4(127, 0, 0, 1)})
	if err != nil {
		t.Fatal(err)
	}
	defer socket.Close()
	m := &media{d: dialog{p: &phone{rtp: socket}, remote: socket.LocalAddr().(*net.UDPAddr)}}

	t.Run("allows completion within configured wait", func(t *testing.T) {
		ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
		defer cancel()
		if err := m.listen(ctx, 2*time.Second, func() (bool, error) { return true, nil }); err != nil {
			t.Fatal(err)
		}
	})
	t.Run("configured wait expires", func(t *testing.T) {
		ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
		defer cancel()
		if err := m.listen(ctx, 60*time.Millisecond, func() (bool, error) { return false, nil }); !errors.Is(err, context.DeadlineExceeded) {
			t.Fatalf("got %v, want deadline exceeded", err)
		}
	})
	t.Run("overall deadline still wins", func(t *testing.T) {
		ctx, cancel := context.WithTimeout(context.Background(), 60*time.Millisecond)
		defer cancel()
		if err := m.listen(ctx, 120*time.Second, func() (bool, error) { return false, nil }); !errors.Is(err, context.DeadlineExceeded) {
			t.Fatalf("got %v, want deadline exceeded", err)
		}
	})
}
