package api

import (
	"bbs-go/internal/models"
	"bbs-go/internal/models/constants"
	"bbs-go/internal/permissions"
	"bbs-go/internal/pkg/common"
	"bbs-go/internal/services"
	"encoding/json"
	"errors"
	"fmt"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/gin-gonic/gin"
)

func setupTruth(t *testing.T) {
	t.Helper()
	if err := setupDailyReviewHandlerTestDB(t).AutoMigrate(&models.TruthPost{}); err != nil {
		t.Fatal(err)
	}
}

func truthRequest(user *models.User, body string) *httptest.ResponseRecorder {
	w := httptest.NewRecorder()
	c, _ := gin.CreateTestContext(w)
	if user != nil {
		common.SetCurrentUser(c, user)
	}
	if body == "" {
		c.Request = httptest.NewRequest("GET", "/api/truth/posts", nil)
		TruthFeed(c)
	} else {
		c.Request = httptest.NewRequest("POST", "/api/truth/ingest", strings.NewReader(body))
		c.Request.Header.Set("Content-Type", "application/json")
		TruthIngest(c)
	}
	return w
}

func TestTruthIngestAndRead(t *testing.T) {
	setupTruth(t)
	user := &models.User{Model: models.Model{Id: 91555}}
	owner := &models.User{Model: models.Model{Id: 1}, Roles: constants.RoleOwner}
	for _, b := range []string{"", "{}"} {
		if errorCode(truthRequest(nil, b).Body.Bytes()) != 1 {
			t.Fatal("login required")
		}
	}
	if errorCode(truthRequest(user, "{}").Body.Bytes()) != 2 {
		t.Fatal("permission required")
	}
	const base = `{"id":"117798663181191821","url":"https://truthsocial.com/@realDonaldTrump/117798663181191821","post_type":"quote","created_at":"2024-03-01T16:00:00Z","content":"hello","version":1`
	const valid = base + `,"analysis":{"title":"标题","translation":"你好","summary":"问候","meaning":"简短问候"}}`
	for _, step := range []struct {
		body string
		code int
		want string
	}{
		{base + `}`, 400, ""}, {valid + `{}`, 400, ""}, {strings.Replace(valid, "hello", strings.Repeat("A", 256<<10), 1), 413, ""},
		{valid, 200, "created"}, {valid, 200, "unchanged"}, {strings.Replace(valid, "hello", "test", 1), 409, ""},
		{strings.Replace(valid, `"version":1`, `"version":2`, 1), 200, "updated"}, {valid, 409, ""},
	} {
		w := truthRequest(owner, step.body)
		if w.Code != step.code || (step.code == 200 && (!responseSucceeded(w.Body.Bytes()) || !strings.Contains(w.Body.String(), step.want))) {
			t.Fatalf("want %d %s got %d %s", step.code, step.want, w.Code, w.Body.String())
		}
	}
	w := truthRequest(user, "")
	if !responseSucceeded(w.Body.Bytes()) || !strings.Contains(w.Body.String(), `"end":"2024-03-02"`) || strings.Count(w.Body.String(), `"version":2`) != 1 {
		t.Fatal(w.Body.String())
	}
}

func TestTruthCardsPaginationAndDates(t *testing.T) {
	setupTruth(t)
	for i := 0; i < 102; i++ {
		id := fmt.Sprint(9007199254740992 + i)
		p := services.TruthDelivery{ID: id, Version: 1, URL: "https://truthsocial.com/@realDonaldTrump/" + id, CreatedAt: time.Date(2024, 3, 1, 16, 0, 0, 0, time.UTC), PostType: []string{"original", "quote", "repost"}[i%3], Content: []string{"", "https://example.org/", "RT @test"}[i%3], Media: []string{"javascript:bad", "https://invalid.test/x"}, ReferenceURL: "https://truthsocial.com@evil.test/"}
		if i == 101 {
			p.CreatedAt = p.CreatedAt.Add(-14 * 24 * time.Hour)
		}
		if _, err := services.TruthSave(p); err != nil {
			t.Fatal(err)
		}
	}
	a, err := services.TruthList("", "")
	if err != nil || len(a.Items) != 100 || a.Next == "" {
		t.Fatalf("page 1 %d %s %v", len(a.Items), a.Next, err)
	}
	b, err := services.TruthList(a.End, a.Next)
	if err != nil || len(b.Items) != 1 || b.Next != "" {
		t.Fatalf("page 2 %d %v", len(b.Items), err)
	}
	seen := map[string]bool{}
	for _, raw := range append(a.Items, b.Items...) {
		var p services.TruthDelivery
		if err := json.Unmarshal(raw, &p); err != nil || seen[p.ID] || p.ReferenceURL != "" || len(p.Media) != 0 || p.Analysis != nil {
			t.Fatal(string(raw))
		}
		seen[p.ID] = true
	}
	if _, err := services.TruthList(a.End, "broken"); !errors.Is(err, services.ErrTruthInvalid) {
		t.Fatal(err)
	}
}

func TestTruthIngestWithDedicatedRole(t *testing.T) {
	db := setupDailyReviewHandlerTestDB(t)
	if err := db.AutoMigrate(&models.TruthPost{}); err != nil {
		t.Fatal(err)
	}
	if err := services.PermissionService.SyncDefinitions(); err != nil {
		t.Fatal(err)
	}
	permission := services.PermissionService.GetByCode(permissions.PermissionTruthIngest.Code)
	if permission == nil {
		t.Fatal("missing Truth Social permission")
	}
	user := &models.User{Model: models.Model{Id: 91556}}
	now := time.Now().UnixMilli()
	role := &models.Role{Type: 1, Code: "truth-sync", Name: "Truth sync", Status: constants.StatusOk, CreateTime: now, UpdateTime: now}
	if err := db.Create(role).Error; err != nil {
		t.Fatal(err)
	}
	if err := db.Create(&models.RolePermission{RoleId: role.Id, PermissionId: permission.Id, CreateTime: now}).Error; err != nil {
		t.Fatal(err)
	}
	if err := db.Create(&models.UserRole{UserId: user.Id, RoleId: role.Id, CreateTime: now}).Error; err != nil {
		t.Fatal(err)
	}
	services.PermissionService.InvalidateUser(user.Id)
	t.Cleanup(func() { services.PermissionService.InvalidateUser(user.Id) })
	if services.PermissionService.HasPermission(user, permissions.PermissionKalshiIngest.Code) {
		t.Fatal("unrelated permission granted")
	}
	body := `{"id":"123","url":"https://truthsocial.com/@realDonaldTrump/123","post_type":"repost","created_at":"2024-04-02T00:00:00Z","version":3,"content":"RT @test"}`
	if w := truthRequest(user, body); w.Code != 200 || !responseSucceeded(w.Body.Bytes()) {
		t.Fatal(w.Body.String())
	}
}
