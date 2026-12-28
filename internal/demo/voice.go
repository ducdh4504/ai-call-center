package demo

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"slices"

	"ai-call-center/internal/storage"
)

type VoiceRegion struct {
	Region string   `json:"region"`
	Voices []string `json:"voices"`
}

var VoiceCatalog = []VoiceRegion{
	{"Northern", []string{"Mai Anh", "Minh Đức", "Ngọc Huyền", "Ngọc Linh", "Phạm Tuyên", "Quỳnh Anh", "Thanh Bình", "Trúc Ly", "Xuân Vĩnh", "Đoan Trang"}},
	{"Central", []string{"Ngọc Trân", "Quang Sơn"}},
	{"Southern", []string{"Adam", "Kim Thanh", "Minh Triết", "Mỹ Duyên", "Thái Sơn", "Thùy Dung", "Thục Đoan", "Đức Trí"}},
	{"Additional GPUStack presets", []string{"Adam bựa", "Thiện Minh", "Hải Đăng", "Thiền Tâm Đức", "Quốc Tuấn"}},
	{"Northern presets pending GPUStack support", []string{"Anh Khôi", "Minh Quân", "Mạnh Dũng"}},
}

func ValidVoice(voice string) bool {
	for _, region := range VoiceCatalog {
		if slices.Contains(region.Voices, voice) {
			return true
		}
	}
	return false
}

func ValidateProfiles(profiles storage.VoiceProfiles) error {
	if !ValidVoice(profiles.Consultant) {
		return errors.New("Select a supported AI Consultant voice.")
	}
	if !ValidVoice(profiles.Customer) {
		return errors.New("Select a supported Simulated Customer voice.")
	}
	return nil
}

func (p *Providers) VoiceProfiles(ctx context.Context, store *storage.Store) (storage.VoiceProfiles, error) {
	profiles, err := store.VoiceProfiles(ctx)
	if errors.Is(err, sql.ErrNoRows) {
		return p.config.VoiceDefaults, nil
	}
	if err == nil {
		err = ValidateProfiles(profiles)
	}
	return profiles, err
}

func (p *Providers) VoiceModel() string { return p.config.TTSModel }

func (p *Providers) Preview(ctx context.Context, voice string, customer bool) (Speech, error) {
	rate := p.config.ConsultantSpeechRate
	if customer {
		rate = 0
	}
	speech, err := p.synthesize(ctx, "Xin chào, đây là giọng đọc mẫu của tổng đài Hướng Nghiệp Á Âu.", voice, rate)
	if err != nil {
		return speech, fmt.Errorf("Voice preview failed: %w", err)
	}
	return speech, nil
}
