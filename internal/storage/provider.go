package storage

import "context"

type ProviderTest struct {
	ID         int64   `json:"id"`
	Role       string  `json:"role"`
	Model      string  `json:"model"`
	Started    int64   `json:"started_ms"`
	Elapsed    float64 `json:"elapsed_ms"`
	HTTPStatus int     `json:"http_status,omitempty"`
	Status     string  `json:"status"`
	Error      string  `json:"error,omitempty"`
	Output     string  `json:"output,omitempty"`
	MediaType  string  `json:"media_type,omitempty"`
}

func (s *Store) SaveProviderTest(ctx context.Context, t ProviderTest, audio []byte) (ProviderTest, error) {
	tx, err := s.db.BeginTx(ctx, nil)
	if err != nil {
		return t, err
	}
	defer tx.Rollback()
	// Provider test audio is a disposable preview. Keep one preview per model.
	if len(audio) > 0 {
		if _, err = tx.ExecContext(ctx, "UPDATE provider_tests SET audio=NULL,media_type='' WHERE role=? AND model=? AND audio IS NOT NULL", t.Role, t.Model); err != nil {
			return t, err
		}
	}
	err = tx.QueryRowContext(ctx, `INSERT INTO provider_tests(role,model,started_ms,elapsed_ms,http_status,status,error,output,audio,media_type)
		VALUES(?,?,?,?,?,?,?,?,?,?) RETURNING id`, t.Role, t.Model, t.Started, t.Elapsed, t.HTTPStatus, t.Status, t.Error, t.Output, audio, t.MediaType).Scan(&t.ID)
	if err != nil {
		return t, err
	}
	return t, tx.Commit()
}
func (s *Store) LastProviderTest(ctx context.Context, role, model string) (ProviderTest, error) {
	t := ProviderTest{Role: role, Model: model}
	err := s.db.QueryRowContext(ctx, `SELECT id,started_ms,elapsed_ms,http_status,status,error,output,media_type
		FROM provider_tests WHERE role=? AND model=? ORDER BY id DESC LIMIT 1`, role, model).Scan(&t.ID, &t.Started, &t.Elapsed, &t.HTTPStatus, &t.Status, &t.Error, &t.Output, &t.MediaType)
	return t, err
}

func (s *Store) LastProviderVerification(ctx context.Context, role, model string) (int64, error) {
	var at int64
	err := s.db.QueryRowContext(ctx, `SELECT COALESCE(MAX(started_ms),0)
		FROM provider_tests WHERE role=? AND model=? AND status='VERIFIED'`, role, model).Scan(&at)
	return at, err
}
func (s *Store) ProviderAudio(ctx context.Context, id int64) ([]byte, string, error) {
	var data []byte
	var media string
	err := s.db.QueryRowContext(ctx, "SELECT audio,media_type FROM provider_tests WHERE id=? AND audio IS NOT NULL", id).Scan(&data, &media)
	return data, media, err
}
