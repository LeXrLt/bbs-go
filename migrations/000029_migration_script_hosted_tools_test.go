package migrations

import (
	"bbs-go/internal/models"
	"testing"
)

func TestHostedToolsPreserveLinks(t *testing.T) {
	db := newSiteNavMigrationTestDB(t)
	if err := db.AutoMigrate(&models.ToolLink{}); err != nil {
		t.Fatal(err)
	}
	if err := db.Migrator().DropColumn(&models.ToolLink{}, "Version"); err != nil {
		t.Fatal(err)
	}
	if err := db.Omit("Version").Create(&models.ToolLink{UserId: 12, Title: "link", CategoryId: 23, Hidden: true, Url: "/calendar"}).Error; err != nil {
		t.Fatal(err)
	}
	for i := 0; i < 2; i++ {
		if err := migrate_hosted_tools(); err != nil {
			t.Fatal(err)
		}
	}
	var old models.ToolLink
	if err := db.First(&old).Error; err != nil || old.Version != 0 || old.Url != "/calendar" || !old.Hidden || old.CategoryId != 23 || !db.Migrator().HasTable(&models.ToolVersion{}) {
		t.Fatal(old, err)
	}
}
