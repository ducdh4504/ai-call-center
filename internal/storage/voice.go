package storage

import "context"

const schemaV6 = `
CREATE TABLE voice_profiles (
	id INTEGER PRIMARY KEY CHECK(id=1),
	consultant TEXT NOT NULL,
	customer TEXT NOT NULL
);
PRAGMA user_version=6;
`

type VoiceProfiles struct {
	Consultant string `json:"consultant"`
	Customer   string `json:"customer"`
}

func (s *Store) VoiceProfiles(ctx context.Context) (VoiceProfiles, error) {
	var profiles VoiceProfiles
	err := s.db.QueryRowContext(ctx, "SELECT consultant,customer FROM voice_profiles WHERE id=1").
		Scan(&profiles.Consultant, &profiles.Customer)
	return profiles, err
}

func (s *Store) SaveVoiceProfiles(ctx context.Context, profiles VoiceProfiles) error {
	_, err := s.db.ExecContext(ctx, `INSERT INTO voice_profiles(id,consultant,customer) VALUES(1,?,?)
		ON CONFLICT(id) DO UPDATE SET consultant=excluded.consultant,customer=excluded.customer`,
		profiles.Consultant, profiles.Customer)
	return err
}

func (s *Store) ResetVoiceProfiles(ctx context.Context) error {
	_, err := s.db.ExecContext(ctx, "DELETE FROM voice_profiles WHERE id=1")
	return err
}
