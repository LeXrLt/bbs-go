package admin

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"bbs-go/internal/middleware"
	"bbs-go/internal/models"
	"bbs-go/internal/models/constants"
	"bbs-go/internal/permissions"
	"bbs-go/internal/pkg/common"
	"bbs-go/internal/pkg/config"
	"bbs-go/internal/services"

	"github.com/gin-gonic/gin"
)

func TestToolCategoryManagement(t *testing.T) {
	db := setupAdminLinkTestDB(t)
	previous := config.Instance
	config.Instance = &config.Config{Language: config.DefaultLanguage}
	services.PermissionService.ClearCache()
	t.Cleanup(func() { config.Instance = previous; services.PermissionService.ClearCache() })
	if err := db.AutoMigrate(&models.Dict{}, &models.DictType{}, &models.ToolLink{}, &models.Role{}, &models.Permission{}, &models.RolePermission{}, &models.UserRole{}); err != nil {
		t.Fatal(err)
	}
	manager := &models.User{Model: models.Model{Id: 321}}
	member := &models.User{Model: models.Model{Id: 322}}
	for _, row := range []any{
		&models.DictType{Code: constants.ToolCategoryDictCode},
		&models.Permission{Model: models.Model{Id: 1}, Code: permissions.PermissionToolManage.Code},
		&models.Role{Model: models.Model{Id: 1}, Code: "moderator"},
		&models.RolePermission{RoleId: 1, PermissionId: 1},
		&models.UserRole{RoleId: 1, UserId: manager.Id},
	} {
		if err := db.Create(row).Error; err != nil {
			t.Fatal(err)
		}
	}
	var user *models.User
	r := gin.New()
	g := r.Group("/api/admin/tool-category", func(ctx *gin.Context) { common.SetCurrentUser(ctx, user) }, middleware.AdminMiddleware)
	g.POST("/list", ToolCategoryList)
	g.POST("/create", ToolCategoryCreate)
	g.POST("/update", ToolCategoryUpdate)
	g.POST("/update_sort", ToolCategoryUpdateSort)
	g.POST("/delete", ToolCategoryRemove)
	request := func(op, body string, success bool) []services.ToolCategoryRow {
		t.Helper()
		w := httptest.NewRecorder()
		req := httptest.NewRequest(http.MethodPost, "/api/admin/tool-category/"+op, strings.NewReader(body))
		req.Header.Set("Content-Type", "application/x-www-form-urlencoded")
		if op == "update_sort" {
			req.Header.Set("Content-Type", "application/json")
		}
		r.ServeHTTP(w, req)
		var response struct {
			Success bool
			Data    []services.ToolCategoryRow
		}
		if err := json.Unmarshal(w.Body.Bytes(), &response); err != nil || response.Success != success {
			t.Fatalf("%s %s: %s", op, body, w.Body.String())
		}
		return response.Data
	}
	request("list", "", false)
	user = member
	request("create", "name=unauthorized", false)
	request("list", "", false)
	user = manager
	request("create", "name=+Markets+&typeId=42&parentId=9&status=1", true)
	request("create", "name=markets", false)
	request("create", "name="+strings.Repeat("测", 21), false)
	request("create", "name=+", false)
	request("create", "name=Research", true)
	if err := db.Create(&models.Dict{TypeId: 42, Name: "other"}).Error; err != nil {
		t.Fatal(err)
	}
	request("update", "id=3&name=spoof&status=0", false)
	request("delete", "id=3", false)
	request("update_sort", "[2,3]", false)
	request("update_sort", "[2,2]", false)
	request("update_sort", "[1]", false)
	rows := request("list", "", true)
	if len(rows) != 2 || rows[0].Name != "Markets" || rows[0].Status != 0 || rows[1].SortNo != 2 {
		t.Fatalf("wrong dictionary or partial reorder: %#v", rows)
	}
	request("update_sort", "[2,1]", true)
	request("update", "id=2&name=Market&status=2", false)
	request("update", "id=2&name=Markets&status=0", false)
	request("update", "id=2&name=Reports&status=1", true)
	if err := db.Create(&models.ToolLink{CategoryId: 2, Hidden: true}).Error; err != nil {
		t.Fatal(err)
	}
	request("delete", "id=2", false)
	rows = request("list", "", true)
	if len(rows) != 2 || rows[0].Name != "Reports" || rows[0].ToolCount != 1 || rows[0].Status != 1 {
		t.Fatalf("wrong categories: %#v", rows)
	}
	request("delete", "id=1", true)
	if len(request("list", "", true)) != 1 {
		t.Fatal("empty category still present")
	}
}
