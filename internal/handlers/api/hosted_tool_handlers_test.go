package api

import (
	"archive/zip"
	"bytes"
	"encoding/json"
	"fmt"
	"mime/multipart"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"sort"
	"strings"
	"testing"

	"bbs-go/internal/models"
	"bbs-go/internal/models/constants"
	"bbs-go/internal/pkg/common"
	"bbs-go/internal/pkg/idcodec"
	"bbs-go/internal/services"

	"github.com/gin-gonic/gin"
	"gorm.io/gorm"
)

func setupHostedTools(t *testing.T) *gorm.DB {
	t.Helper()
	db := setupTools(t)
	if err := db.AutoMigrate(&models.ToolVersion{}); err != nil {
		t.Fatal(err)
	}
	t.Chdir(t.TempDir())
	return db
}

func uploadHTML(user *models.User, id string, input services.HostedToolInput, source string) *httptest.ResponseRecorder {
	w := httptest.NewRecorder()
	ctx, _ := gin.CreateTestContext(w)
	ctx.Request = httptest.NewRequest(http.MethodPost, "/api/tools/html", strings.NewReader(source))
	metadata, _ := json.Marshal(input)
	ctx.Request.Header.Set("Content-Type", "application/octet-stream")
	ctx.Request.Header.Set("X-Tool-Metadata", url.PathEscape(string(metadata)))
	if id != "" {
		ctx.Params = gin.Params{{Key: "id", Value: id}}
	}
	if user != nil {
		common.SetCurrentUser(ctx, user)
	}
	ToolHTMLSave(ctx)
	return w
}

func getHTML(user *models.User, id, version string) *httptest.ResponseRecorder {
	w := httptest.NewRecorder()
	ctx, _ := gin.CreateTestContext(w)
	ctx.Request = httptest.NewRequest(http.MethodGet, "/api/tools/html/"+id+"?version="+version, nil)
	ctx.Params = gin.Params{{Key: "id", Value: id}}
	if user != nil {
		common.SetCurrentUser(ctx, user)
	}
	ToolHTMLRead(ctx)
	return w
}

func uploadZip(user *models.User, input services.HostedToolInput, source []byte) *httptest.ResponseRecorder {
	w := httptest.NewRecorder()
	ctx, _ := gin.CreateTestContext(w)
	ctx.Request = httptest.NewRequest(http.MethodPost, "/api/tools/html", bytes.NewReader(source))
	metadata, _ := json.Marshal(input)
	ctx.Request.Header.Set("Content-Type", "application/zip")
	ctx.Request.Header.Set("X-Tool-Metadata", url.PathEscape(string(metadata)))
	if user != nil {
		common.SetCurrentUser(ctx, user)
	}
	ToolHTMLSave(ctx)
	return w
}

func getSite(user *models.User, id, asset, version string) *httptest.ResponseRecorder {
	w := httptest.NewRecorder()
	ctx, _ := gin.CreateTestContext(w)
	ctx.Request = httptest.NewRequest(http.MethodGet, "/api/tools/site/"+id+"/"+asset+"?version="+version, nil)
	ctx.Params = gin.Params{{Key: "id", Value: id}, {Key: "path", Value: "/" + asset}}
	if user != nil {
		common.SetCurrentUser(ctx, user)
	}
	ToolSiteRead(ctx)
	return w
}

func testZip(t *testing.T, files map[string]string) []byte {
	t.Helper()
	var output bytes.Buffer
	writer := zip.NewWriter(&output)
	for name, content := range files {
		entry, err := writer.Create(name)
		if err != nil {
			t.Fatal(err)
		}
		if _, err := entry.Write([]byte(content)); err != nil {
			t.Fatal(err)
		}
	}
	if err := writer.Close(); err != nil {
		t.Fatal(err)
	}
	return output.Bytes()
}

func uploadFolder(user *models.User, input services.HostedToolInput, files map[string]string) *httptest.ResponseRecorder {
	var body bytes.Buffer
	writer := multipart.NewWriter(&body)
	metadata, _ := json.Marshal(input)
	names := make([]string, 0, len(files))
	for name := range files {
		names = append(names, name)
	}
	sort.Strings(names)
	paths, _ := json.Marshal(names)
	_ = writer.WriteField("metadata", string(metadata))
	_ = writer.WriteField("paths", string(paths))
	for _, name := range names {
		content := files[name]
		part, err := writer.CreateFormFile("files", name)
		if err != nil {
			panic(err)
		}
		if _, err := part.Write([]byte(content)); err != nil {
			panic(err)
		}
	}
	if err := writer.Close(); err != nil {
		panic(err)
	}
	w := httptest.NewRecorder()
	ctx, _ := gin.CreateTestContext(w)
	ctx.Request = httptest.NewRequest(http.MethodPost, "/api/tools/html", &body)
	ctx.Request.Header.Set("Content-Type", writer.FormDataContentType())
	if user != nil {
		common.SetCurrentUser(ctx, user)
	}
	ToolHTMLSave(ctx)
	return w
}

func TestHostedToolBundleAssetsAndSecurity(t *testing.T) {
	setupHostedTools(t)
	author := &models.User{Model: models.Model{Id: 958}}
	source := testZip(t, map[string]string{
		"web-tool/index.html":  `<!doctype html><html><head><link rel="stylesheet" href="css/app.css"></head><body><script src="app.js"></script></body></html>`,
		"web-tool/css/app.css": "body { color: red; }",
		"web-tool/app.js":      "document.body.dataset.ready = 'yes'",
	})
	draft := services.HostedToolInput{ToolInput: services.ToolInput{Title: "多文件工具", Summary: "ZIP 网页"}, Filename: "web-tool.zip", ArtifactType: services.ToolArtifactBundle}
	if w := uploadZip(author, draft, source); w.Code != 200 {
		t.Fatal(w.Code, w.Body.String())
	}
	list, err := services.ListTools(author)
	if err != nil || len(list.Items) != 1 || list.Items[0].ArtifactType != services.ToolArtifactBundle {
		t.Fatal(list, err)
	}
	id := list.Items[0].ID
	if w := getSite(author, id, "index.html", "0"); w.Code != 200 || !strings.Contains(w.Body.String(), "app.js") || !strings.Contains(w.Header().Get("Content-Security-Policy"), "sandbox allow-scripts") {
		t.Fatal(w.Code, w.Header(), w.Body.String())
	}
	if w := getSite(author, id, "css/app.css", "0"); w.Code != 200 || !strings.Contains(w.Body.String(), "color: red") {
		t.Fatal(w.Code, w.Body.String())
	}
	if w := getSite(author, id, "../internal/models.go", "0"); w.Code != 400 && w.Code != 404 {
		t.Fatal("path traversal accepted", w.Code)
	}
}

func TestHostedToolFolderUpload(t *testing.T) {
	setupHostedTools(t)
	author := &models.User{Model: models.Model{Id: 959}}
	draft := services.HostedToolInput{ToolInput: services.ToolInput{Title: "文件夹工具", Summary: "folder"}, Filename: "folder.zip"}
	w := uploadFolder(author, draft, map[string]string{
		"folder/index.html": `<!doctype html><body>folder</body>`,
		"folder/app.js":     "console.log('folder')",
	})
	if w.Code != 200 {
		t.Fatal(w.Code, w.Body.String())
	}
	list, err := services.ListTools(author)
	if err != nil || len(list.Items) != 1 || list.Items[0].ArtifactType != services.ToolArtifactBundle {
		t.Fatal(list, err)
	}
}

func TestHostedToolVersionsAndPermissions(t *testing.T) {
	db := setupHostedTools(t)
	author := &models.User{Model: models.Model{Id: 950}}
	other := &models.User{Model: models.Model{Id: 951}}
	admin := &models.User{Model: models.Model{Id: 952}, Roles: constants.RoleOwner}
	draft := services.HostedToolInput{ToolInput: services.ToolInput{Title: "自选 + 研究", Summary: "独立页面"}, Filename: "工具.HTML"}
	source := func(n int) string {
		return fmt.Sprintf(`<!doctype html><body>版本%d<script>document.title="ok"</script></body>`, n)
	}
	expect := func(w *httptest.ResponseRecorder, status int) {
		t.Helper()
		if w.Code != status || responseSucceeded(w.Body.Bytes()) != (status == 200) {
			t.Fatalf("expected %d got %d: %.200s", status, w.Code, w.Body.String())
		}
	}
	expect(uploadHTML(author, "", draft, source(1)), 200)
	list, err := services.ListTools(other)
	if err != nil || len(list.Items) != 1 {
		t.Fatalf("directory: %#v %v", list, err)
	}
	app := list.Items[0]
	id := app.ID
	if app.Title != draft.Title || app.Version != 1 || app.URL != "/tools/app/"+id {
		t.Fatal(app)
	}
	if responseSucceeded(getHTML(nil, id, "0").Body.Bytes()) {
		t.Fatal("unauthenticated read")
	}
	w := getHTML(other, id, "0")
	expect(w, 200)
	if w.Header().Get("Cache-Control") != "private, no-store" || !strings.HasPrefix(w.Header().Get("Content-Type"), "application/json") || w.Header().Get("X-Content-Type-Options") != "nosniff" || !strings.Contains(w.Header().Get("Content-Security-Policy"), "sandbox") || strings.Contains(w.Body.String(), "<script>") || strings.Contains(w.Body.String(), "history") {
		t.Fatal(w.Header(), w.Body.String())
	}
	draft.Version = 1
	for _, u := range []*models.User{other, admin} {
		expect(uploadHTML(u, id, draft, source(2)), 404)
		expect(toolRequest(u, ToolRemove, id, `{}`), 404)
	}
	expect(toolRequest(author, ToolUpdate, id, `{"title":"改类型","summary":"不能覆盖","url":"/test"}`), 404)
	expect(toolRequest(admin, ToolVisibility, id, `{"hidden":true}`), 200)
	expect(getHTML(other, id, "0"), 404)
	expect(getHTML(admin, id, "0"), 200)
	for i := 2; i <= 7; i++ {
		draft.Version = int64(i - 1)
		expect(uploadHTML(author, id, draft, source(i)), 200)
	}
	expect(uploadHTML(author, id, draft, source(8)), 412)
	draft.Version, draft.Filename, draft.Summary = 7, "", "仅更新说明"
	expect(uploadHTML(author, id, draft, ""), 200)
	expect(getHTML(other, id, "0"), 404)
	expect(getHTML(author, id, "2"), 404)
	expect(getHTML(admin, id, "3"), 404)
	expect(getHTML(author, id, "3"), 200)
	expect(getHTML(author, id, "-1"), 400)
	expect(toolRequest(admin, ToolVisibility, id, `{"hidden":false}`), 200)
	expect(getHTML(other, id, "3"), 404)
	expect(getHTML(other, id, "0"), 200)
	var current struct{ Data services.HostedTool }
	w = getHTML(author, id, "0")
	expect(w, 200)
	if err := json.Unmarshal(w.Body.Bytes(), &current); err != nil {
		t.Fatal(err)
	}
	data := current.Data
	if data.HTML != source(7) || data.Version != 7 || len(data.History) != 5 || data.History[4].Version != 3 || data.History[0].Version != 7 || strings.Contains(w.Body.String(), "fileKey") {
		t.Fatalf("unexpected version: %#v", data)
	}
	list, err = services.ListTools(other)
	if err != nil || len(list.Items) != 1 || list.Items[0].URL != app.URL || list.Items[0].Summary != draft.Summary || list.Items[0].Version != 7 {
		t.Fatal(list, err)
	}
	checkStored := func(n int64) {
		t.Helper()
		files, err := os.ReadDir("data/tools")
		if err != nil || int64(len(files)) != n {
			t.Fatal(files, err)
		}
		var count int64
		if err := db.Model(&models.ToolVersion{}).Count(&count).Error; err != nil || count != n {
			t.Fatal(count, err)
		}
	}
	checkStored(5)
	// A failed metadata insert must leave the previous release and bytes intact.
	if err := db.Exec(`CREATE TRIGGER fail_version BEFORE INSERT ON t_tool_version BEGIN SELECT RAISE(ABORT, 'write failed'); END`).Error; err != nil {
		t.Fatal(err)
	}
	draft.Filename = "update.html"
	expect(uploadHTML(author, id, draft, source(8)), 500)
	checkStored(5)
	if app, err := services.ReadHostedTool(author, idcodec.Decode(id), 0); err != nil || app.HTML != source(7) {
		t.Fatal(app, err)
	}
	expect(toolRequest(author, ToolRemove, id, `{}`), 200)
	expect(getHTML(author, id, "0"), 404)
	checkStored(0)
}

func TestHostedToolValidation(t *testing.T) {
	db := setupHostedTools(t)
	author := &models.User{Model: models.Model{Id: 956}}
	input := services.HostedToolInput{ToolInput: services.ToolInput{Title: "文件", Summary: "介绍"}, Filename: "app.htm"}
	const source = "<p>local</p>"
	if responseSucceeded(uploadHTML(nil, "", input, source).Body.Bytes()) {
		t.Fatal("anonymous publish")
	}
	author.ForbiddenEndTime = -1
	if responseSucceeded(uploadHTML(author, "", input, source).Body.Bytes()) {
		t.Fatal("forbidden publish")
	}
	author.ForbiddenEndTime = 0
	for _, key := range []string{"", "a.png", "a.html.js", "../tool.html", `C:\tool.html`, "a\n.htm"} {
		bad := input
		bad.Filename = key
		if w := uploadHTML(author, "", bad, source); w.Code != 400 {
			t.Errorf("accepted %q: %s", key, w.Body.String())
		}
	}
	for _, s := range []string{"", "not html", "\x00", "<p>\xff</p>", "<!doctype html>", "<!--comment-->"} {
		if w := uploadHTML(author, "", input, s); w.Code != 400 {
			t.Errorf("accepted %q: %s", s, w.Body.String())
		}
	}
	large := source + strings.Repeat(" ", services.MaxToolBytes-len(source))
	if w := uploadHTML(author, "", input, large+" "); w.Code != 413 {
		t.Fatal(w.Code)
	}
	if w := toolRequest(author, ToolHTMLSave, "", `{}`); w.Code != 415 {
		t.Fatal(w.Code)
	}
	if err := services.SaveToolCategory(0, "分析", 0); err != nil {
		t.Fatal(err)
	}
	if w := uploadHTML(author, "", input, source); w.Code != 409 {
		t.Fatal(w.Code)
	}
	var category models.Dict
	if err := db.First(&category).Error; err != nil {
		t.Fatal(err)
	}
	input.CategoryID = category.Id
	if w := uploadHTML(author, "", input, large); w.Code != 200 || !responseSucceeded(w.Body.Bytes()) {
		t.Fatal(w.Code, w.Body.String())
	}
	var link models.ToolLink
	if err := db.First(&link).Error; err != nil || link.CategoryId != category.Id {
		t.Fatal(link, err)
	}
	if err := db.Create(&models.ToolLink{Title: "链接", UserId: author.Id, Url: "/calendar"}).Error; err != nil {
		t.Fatal(err)
	}
	var external models.ToolLink
	if err := db.Where("version = 0").First(&external).Error; err != nil {
		t.Fatal(err)
	}
	id := idcodec.Encode(external.Id)
	if w := uploadHTML(author, id, input, source); w.Code != 404 {
		t.Fatal("converted link", w.Code)
	}
	if w := getHTML(author, id, "0"); w.Code != 404 {
		t.Fatal("read link as HTML", w.Code)
	}
}
