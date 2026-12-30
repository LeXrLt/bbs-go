package migrations

import (
	"bbs-go/internal/models"
	"testing"
)

func TestHostedToolBundlesAddArtifactMetadata(t *testing.T) {
	db := newSiteNavMigrationTestDB(t)
	if err := db.AutoMigrate(&models.ToolLink{}, &models.ToolVersion{}); err != nil {
		t.Fatal(err)
	}
	if !db.Migrator().HasColumn(&models.ToolLink{}, "ArtifactType") || !db.Migrator().HasColumn(&models.ToolVersion{}, "EntryPath") || !db.Migrator().HasColumn(&models.ToolVersion{}, "FileCount") {
		t.Fatal("hosted tool artifact columns are missing")
	}
	if err := migrate_hosted_tool_bundles(); err != nil {
		t.Fatal(err)
	}
}
