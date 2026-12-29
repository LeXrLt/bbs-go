package api

import (
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"bbs-go/internal/cache"
	"bbs-go/internal/handlers/admin"
	"bbs-go/internal/models"
	"bbs-go/internal/models/constants"
	"bbs-go/internal/pkg/common"
	"bbs-go/internal/pkg/config"

	"github.com/gin-gonic/gin"
	"github.com/tidwall/gjson"
)

func TestSiteLogoLinkSettings(t *testing.T) {
	setupCommentHandlerTestDB(t)
	config.Instance.Installed = true
	config.Instance.LoginRequired = true
	t.Cleanup(func() { cache.SysConfigCache.Invalidate(constants.SysConfigSiteLogoLink) })

	save := func(body string, wantSuccess bool) {
		t.Helper()
		w := httptest.NewRecorder()
		ctx, _ := gin.CreateTestContext(w)
		ctx.Request = httptest.NewRequest(http.MethodPost, "/api/admin/sys-config/save", strings.NewReader(body))
		admin.SysConfigSave(ctx)
		success := gjson.Get(w.Body.String(), "success")
		if !success.Exists() || success.Bool() != wantSuccess {
			t.Fatalf("save %s: expected success=%t, got %s", body, wantSuccess, w.Body)
		}
	}
	check := func(handler gin.HandlerFunc, loggedIn bool, want string) {
		t.Helper()
		w := httptest.NewRecorder()
		ctx, _ := gin.CreateTestContext(w)
		ctx.Request = httptest.NewRequest(http.MethodGet, "/api/config/configs", nil)
		if loggedIn {
			common.SetCurrentUser(ctx, &models.User{Model: models.Model{Id: 1}})
		}
		handler(ctx)
		result := gjson.Parse(w.Body.String())
		if !result.Get("success").Bool() || result.Get("data.siteLogoLink").String() != want {
			t.Fatalf("expected logo link %q, got %q", want, result.Get("data.siteLogoLink").String())
		}
	}

	check(ConfigConfigs, true, "")
	const path = "/topics/category/newest?roleName=用户#today"
	save(`{"siteLogoLink":"  `+path+`  "}`, true)
	check(admin.SysConfigConfigs, true, path)
	check(ConfigConfigs, true, path)
	check(ConfigConfigs, false, "")
	for _, invalid := range []string{
		`null`, `false`, `"topics/19"`, `"//example.com"`, `"/\\example.com"`,
		`"/a/..//example.com"`, `"/%2fexample.com"`, `"/\texample.com"`,
		`"javascript:alert(1)"`, `"http://example.com"`, `"https:///bad"`,
		`"https://user@example.com"`, `"https://example.com:99999"`,
	} {
		save(`{"siteLogoLink":`+invalid+`}`, false)
	}
	check(ConfigConfigs, true, path)
	save(`{"siteLogoLink":"https://example.com/blog"}`, true)
	check(ConfigConfigs, true, "https://example.com/blog")
	save(`{"siteLogoLink":"  "}`, true)
	check(ConfigConfigs, true, "")
}
