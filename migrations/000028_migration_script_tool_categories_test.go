package migrations

import (
	"testing"

	"bbs-go/internal/models"
	"bbs-go/internal/models/constants"
)

func TestMigrateToolCategoriesPreservesExistingTools(t *testing.T) {
	db := newSiteNavMigrationTestDB(t)
	if err := db.AutoMigrate(&models.DictType{}, &models.Dict{}, &models.ToolLink{}); err != nil {
		t.Fatal(err)
	}
	if err := db.Migrator().DropColumn(&models.ToolLink{}, "CategoryId"); err != nil {
		t.Fatal(err)
	}
	if err := db.Omit("CategoryId").Create(&models.ToolLink{Title: "Existing", Hidden: true, UserId: 8}).Error; err != nil {
		t.Fatal(err)
	}
	for i := 0; i < 2; i++ {
		if err := migrate_tool_categories(); err != nil {
			t.Fatal(err)
		}
	}
	var dicts []models.DictType
	if err := db.Where("code = ?", constants.ToolCategoryDictCode).Find(&dicts).Error; err != nil || len(dicts) != 1 {
		t.Fatalf("dictionary: %#v, %v", dicts, err)
	}
	var tool models.ToolLink
	if err := db.First(&tool).Error; err != nil || tool.CategoryId != 0 || !tool.Hidden || tool.UserId != 8 || tool.Title != "Existing" {
		t.Fatalf("changed tool: %#v, %v", tool, err)
	}
}
