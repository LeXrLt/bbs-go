package api

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"bbs-go/internal/models"
	"bbs-go/internal/models/constants"
	"bbs-go/internal/permissions"
	"bbs-go/internal/pkg/common"
	"bbs-go/internal/pkg/idcodec"
	"bbs-go/internal/services"

	"github.com/gin-gonic/gin"
	"github.com/mlogclub/simple/sqls"
	"gorm.io/gorm"
)

func setupTools(t *testing.T) *gorm.DB {
	t.Helper()
	db := setupDailyReviewHandlerTestDB(t)
	if err := db.AutoMigrate(&models.User{}, &models.ToolLink{}, &models.DictType{}, &models.Dict{}); err != nil {
		t.Fatal(err)
	}
	if err := db.Create(&models.DictType{Code: constants.ToolCategoryDictCode}).Error; err != nil {
		t.Fatal(err)
	}
	old := idcodec.Instance
	idcodec.Init(1)
	services.PermissionService.ClearCache()
	t.Cleanup(func() { idcodec.Instance = old; services.PermissionService.ClearCache() })
	return db
}

func toolRequest(user *models.User, handler gin.HandlerFunc, id, body string) *httptest.ResponseRecorder {
	w := httptest.NewRecorder()
	ctx, _ := gin.CreateTestContext(w)
	method := http.MethodPost
	if body == "" {
		method = http.MethodGet
	}
	ctx.Request = httptest.NewRequest(method, "/api/tools", strings.NewReader(body))
	ctx.Request.Header.Set("Content-Type", "application/json")
	ctx.Params = gin.Params{{Key: "id", Value: id}}
	if user != nil {
		common.SetCurrentUser(ctx, user)
	}
	handler(ctx)
	return w
}

func TestToolDirectoryOwnershipAndModeration(t *testing.T) {
	db := setupTools(t)
	author := &models.User{Model: models.Model{Id: 711}, Nickname: "发布人", Avatar: "/avatar.png", Username: sqls.SqlNullString("private-login"), Email: sqls.SqlNullString("private@example.test"), Password: "test-only-hash"}
	other := &models.User{Model: models.Model{Id: 712}}
	admin := &models.User{Model: models.Model{Id: 713}, Roles: constants.RoleOwner}
	if err := db.Create(author).Error; err != nil {
		t.Fatal(err)
	}
	list := func(user *models.User, count int) services.ToolDirectory {
		t.Helper()
		w := toolRequest(user, ToolList, "", "")
		var response struct {
			Success bool
			Data    services.ToolDirectory
		}
		if err := json.Unmarshal(w.Body.Bytes(), &response); err != nil || !response.Success || len(response.Data.Items) != count || response.Data.Items == nil {
			t.Fatalf("directory for user %d: %s", user.Id, w.Body.String())
		}
		for _, private := range []string{"private-login", "private@example.test", "test-only-hash", `"password"`, `"email"`} {
			if strings.Contains(w.Body.String(), private) {
				t.Fatalf("exposed %s", private)
			}
		}
		return response.Data
	}
	const draft = `{"title":"  复盘  ","summary":" 查看复盘 ","url":" /daily-review#prosus ","userId":712,"hidden":true}`
	const updated = `{"title":"工具","summary":"说明","url":"https://example.org/app?q=1","hidden":false,"userId":712}`
	const hide = `{"hidden":true}`
	const restore = `{"hidden":false}`
	list(author, 0)
	if w := toolRequest(author, ToolCreate, "", draft); !responseSucceeded(w.Body.Bytes()) {
		t.Fatal(w.Body.String())
	}
	item := list(author, 1).Items[0]
	if !item.Mine || item.Hidden || item.ID == "" || item.Title != "复盘" || item.URL != "/daily-review#prosus" || item.Author.Nickname != author.Nickname || item.Author.Avatar != author.Avatar || item.UpdateTime <= 0 {
		t.Fatalf("invalid item: %#v", item)
	}
	if page := list(other, 1); page.CanManage || page.Items[0].Mine {
		t.Fatal("incorrect ownership")
	}
	write := func(user *models.User, handler gin.HandlerFunc, body string, success bool) {
		t.Helper()
		w := toolRequest(user, handler, item.ID, body)
		if responseSucceeded(w.Body.Bytes()) != success || w.Code >= 500 {
			t.Fatalf("unexpected response %d: %s", w.Code, w.Body.String())
		}
	}
	write(other, ToolUpdate, updated, false)
	write(other, ToolRemove, `{}`, false)
	write(author, ToolVisibility, hide, false)
	if list(author, 1).Items[0].Title != "复盘" {
		t.Fatal("unauthorized edit")
	}
	write(author, ToolUpdate, updated, true)
	if list(other, 1).Items[0].URL != "https://example.org/app?q=1" {
		t.Fatal("edit not visible")
	}
	write(admin, ToolRemove, `{}`, false)
	write(admin, ToolVisibility, hide, true)
	list(other, 0)
	if page := list(admin, 1); !page.CanManage || !page.Items[0].Hidden {
		t.Fatal("moderation list missing hidden link")
	}
	write(admin, ToolVisibility, `{}`, false)
	write(author, ToolUpdate, draft, true)
	write(author, ToolVisibility, restore, false)
	if item := list(author, 1).Items[0]; !item.Hidden || !item.Mine {
		t.Fatal("owner changed visibility or ownership")
	}
	list(other, 0)
	write(admin, ToolUpdate, updated, true)
	write(admin, ToolVisibility, restore, true)
	if list(other, 1).Items[0].Title != "工具" {
		t.Fatal("moderator edit missing")
	}
	write(author, ToolRemove, `{}`, true)
	list(admin, 0)
}

func TestToolDirectoryRequiresLoginAndValidInput(t *testing.T) {
	db := setupTools(t)
	user := &models.User{Model: models.Model{Id: 818}}
	const valid = `{"title":"Title","url":"/calendar","summary":"Summary"}`
	for _, handler := range []gin.HandlerFunc{ToolList, ToolCreate, ToolUpdate, ToolRemove, ToolVisibility} {
		if w := toolRequest(nil, handler, "1", valid); responseSucceeded(w.Body.Bytes()) || errorCode(w.Body.Bytes()) != 1 {
			t.Fatal(w.Body.String())
		}
	}
	for _, unsafe := range []string{"", "http://example.org", "file:///tmp/test", "javascript:alert(1)", "data:text/html,hello", "//example.org", `/\example.org`, "/%2Fexample.org", "https://user:pass@example.org", "https://example.org:99999", "https://", "/" + strings.Repeat("x", 2048)} {
		input, _ := json.Marshal(services.ToolInput{Title: "标题", Summary: "说明", URL: unsafe})
		if w := toolRequest(user, ToolCreate, "", string(input)); w.Code != http.StatusBadRequest {
			t.Fatalf("accepted URL %q", unsafe)
		}
	}
	for _, body := range []string{"{", `{}`, strings.Replace(valid, "Title", "  ", 1), strings.Replace(valid, "Title", strings.Repeat("测", 31), 1), strings.Replace(valid, "Summary", strings.Repeat("测", 101), 1)} {
		if w := toolRequest(user, ToolCreate, "", body); w.Code != http.StatusBadRequest {
			t.Fatalf("accepted input %q", body)
		}
	}
	if w := toolRequest(user, ToolUpdate, "0", valid); responseSucceeded(w.Body.Bytes()) {
		t.Fatal("invalid ID treated as create")
	}
	user.ForbiddenEndTime = -1
	if w := toolRequest(user, ToolCreate, "", valid); responseSucceeded(w.Body.Bytes()) {
		t.Fatal("muted user created a link")
	}
	var count int64
	if err := db.Model(&models.ToolLink{}).Count(&count).Error; err != nil || count != 0 {
		t.Fatal(count, err)
	}
	if _, ok := permissions.FindByCode("dashboard.tool.manage"); !ok {
		t.Fatal("moderation permission not registered")
	}
}

func TestToolCategorySelectionAndVisibility(t *testing.T) {
	db := setupTools(t)
	author := &models.User{Model: models.Model{Id: 840}}
	const draft = `{"title":"会议信息","summary":"跟踪会议","url":"/calendar"}`
	list := func() services.ToolDirectory {
		t.Helper()
		page, err := services.ListTools(author)
		if err != nil || len(page.Items) != 1 {
			t.Fatalf("unexpected directory: %#v, %v", page, err)
		}
		return page
	}
	write := func(id, body string, wantStatus int) {
		t.Helper()
		handler := ToolCreate
		if id != "" {
			handler = ToolUpdate
		}
		w := toolRequest(author, handler, id, body)
		if w.Code != wantStatus || responseSucceeded(w.Body.Bytes()) != (wantStatus == http.StatusOK) {
			t.Fatalf("unexpected status %d: %s", w.Code, w.Body.String())
		}
	}
	write("", draft, http.StatusOK)
	item := list().Items[0]
	if item.CategoryID != 0 {
		t.Fatal("tool without a category must remain uncategorized")
	}
	var dict models.DictType
	if err := db.Where("code = ?", constants.ToolCategoryDictCode).First(&dict).Error; err != nil {
		t.Fatal(err)
	}
	entries := []models.Dict{
		{Model: models.Model{Id: 10}, TypeId: dict.Id, Name: "日历", Value: "internal value"},
		{Model: models.Model{Id: 11}, TypeId: dict.Id, Name: "停用", Status: 1},
		{Model: models.Model{Id: 12}, TypeId: dict.Id + 1, Name: "其他字典"},
	}
	if err := db.Create(&entries).Error; err != nil {
		t.Fatal(err)
	}
	page := list()
	if len(page.Categories) != 1 || page.Categories[0].ID != 10 || page.Items[0].CategoryID != 0 {
		t.Fatalf("unexpected options: %#v", page)
	}
	for _, value := range []string{"0", "-1", "11", "12", "888"} {
		write("", strings.Replace(draft, "{", `{"categoryId":`+value+`,`, 1), http.StatusConflict)
	}
	write("", draft, http.StatusConflict)
	assigned := strings.Replace(draft, "{", `{"categoryId":10,`, 1)
	write(item.ID, assigned, http.StatusOK)
	if list().Items[0].CategoryID != 10 {
		t.Fatal("category change did not persist")
	}
	if err := services.SaveToolCategory(10, "市场日历", 1); err != nil {
		t.Fatal(err)
	}
	if page := list(); len(page.Categories) != 0 || page.Items[0].CategoryID != 0 {
		t.Fatalf("disabled category exposed: %#v", page)
	}
	write(item.ID, assigned, http.StatusConflict)
	write(item.ID, draft, http.StatusOK)
	if err := services.SaveToolCategory(10, "市场日历", 0); err != nil {
		t.Fatal(err)
	}
	if page := list(); page.Items[0].CategoryID != 10 || page.Categories[0].Name != "市场日历" {
		t.Fatal("renamed and restored category lost its links")
	}
}
