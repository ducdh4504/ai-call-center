package audio

import (
	"context"
	"crypto/sha256"
	"io"
	"os"
	"path/filepath"
	"slices"
	"strconv"
	"testing"
)

type testTone struct{}

func (testTone) Read(p []byte) (int, error) {
	for i := range p {
		p[i] = 0x50
	} // a constant non-silent signed PCM sample
	return len(p), nil
}

func TestSplitPreservesEverySample(t *testing.T) {
	cases := []struct {
		seconds int
		lengths []int
	}{
		{12, []int{12}}, {25, []int{25}}, {33, []int{25, 8}},
		{50, []int{25, 25}}, {300, []int{25, 25, 25, 25, 25, 25, 25, 25, 25, 25, 25, 25}},
	}
	for _, tc := range cases {
		t.Run(strconv.Itoa(tc.seconds), func(t *testing.T) {
			dir := t.TempDir()
			source := filepath.Join(dir, "source.wav")
			if err := writeChunk(source, testTone{}, uint32(tc.seconds*SampleRate*2)); err != nil {
				t.Fatal(err)
			}
			pieces, err := Split(context.Background(), source, dir, 25)
			if err != nil {
				t.Fatal(err)
			}
			actual := sha256.New()
			var lengths []int
			var tail int64
			for _, p := range pieces {
				f, err := os.Open(filepath.Join(dir, p.File))
				if err != nil {
					t.Fatal(err)
				}
				n, offset, err := wavData(f)
				if err != nil {
					f.Close()
					t.Fatal(err)
				}
				if p.StartSample != tail || int64(n) != p.EndSample-p.StartSample {
					t.Fatalf("bad range: %+v", p)
				}
				if _, err = io.Copy(actual, io.NewSectionReader(f, offset, int64(n)*2)); err != nil {
					f.Close()
					t.Fatal(err)
				}
				f.Close()
				tail = p.EndSample
				lengths = append(lengths, int(n)/SampleRate)
			}
			expected := sha256.New()
			if _, err = io.CopyN(expected, testTone{}, int64(tc.seconds*SampleRate*2)); err != nil {
				t.Fatal(err)
			}
			if !slices.Equal(lengths, tc.lengths) || tail != int64(tc.seconds*SampleRate) || !slices.Equal(actual.Sum(nil), expected.Sum(nil)) {
				t.Fatalf("lengths=%v tail=%d or samples differ", lengths, tail)
			}
		})
	}
}

type silence struct{}

func (silence) Read(p []byte) (int, error) { clear(p); return len(p), nil }

func TestQuietBoundaryPreservesFractionalTail(t *testing.T) {
	dir := t.TempDir()
	source := filepath.Join(dir, "source.wav")
	quietEnd := int64(24*SampleRate + SampleRate/2)
	total := int64(30*SampleRate + 79)
	pcm := io.MultiReader(io.LimitReader(testTone{}, 24*SampleRate*2), io.LimitReader(silence{}, SampleRate), testTone{})
	if err := writeChunk(source, pcm, uint32(total*2)); err != nil {
		t.Fatal(err)
	}
	pieces, err := Split(context.Background(), source, dir, 25)
	if err != nil {
		t.Fatal(err)
	}
	if len(pieces) != 2 || pieces[0].EndSample != quietEnd || pieces[1].StartSample != quietEnd || pieces[1].EndSample != total {
		t.Fatalf("unexpected boundaries: %+v", pieces)
	}
}
