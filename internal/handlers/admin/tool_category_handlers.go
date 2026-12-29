package admin

import (
	"errors"
	"log/slog"

	"bbs-go/internal/pkg/ginx"
	"bbs-go/internal/pkg/locales"
	"bbs-go/internal/services"

	"github.com/gin-gonic/gin"
	"gorm.io/gorm"
)

func ToolCategoryList(ctx *gin.Context) {
	rows, err := services.ListToolCategories()
	writeToolCategories(ctx, rows, err)
}

func ToolCategoryCreate(ctx *gin.Context) {
	writeToolCategories(ctx, nil, services.SaveToolCategory(0, ctx.PostForm("name"), 0))
}

func ToolCategoryUpdate(ctx *gin.Context) {
	var input struct {
		ID     int64  `form:"id" binding:"gt=0"`
		Name   string `form:"name"`
		Status *int   `form:"status" binding:"required"`
	}
	if ginx.BindForm(ctx, &input) != nil {
		writeToolCategories(ctx, nil, services.ErrToolCategoryInvalid)
		return
	}
	writeToolCategories(ctx, nil, services.SaveToolCategory(input.ID, input.Name, *input.Status))
}

func ToolCategoryRemove(ctx *gin.Context) {
	var input struct {
		ID int64 `form:"id" binding:"gt=0"`
	}
	if ginx.BindForm(ctx, &input) != nil {
		writeToolCategories(ctx, nil, services.ErrToolCategoryChanged)
		return
	}
	writeToolCategories(ctx, nil, services.DeleteToolCategory(input.ID))
}

func ToolCategoryUpdateSort(ctx *gin.Context) {
	var ids []int64
	if ginx.BindJSON(ctx, &ids) != nil {
		writeToolCategories(ctx, nil, services.ErrToolCategoryChanged)
		return
	}
	writeToolCategories(ctx, nil, services.SortToolCategories(ids))
}

func writeToolCategories(ctx *gin.Context, data any, err error) {
	var key string
	switch {
	case err == nil:
		ginx.WriteJSON(ctx, data)
		return
	case errors.Is(err, services.ErrToolCategoryInvalid):
		key = "invalid"
	case errors.Is(err, services.ErrToolCategoryDuplicate):
		key = "duplicate"
	case errors.Is(err, services.ErrToolCategoryUsed):
		key = "used"
	case errors.Is(err, services.ErrToolCategoryChanged), errors.Is(err, gorm.ErrRecordNotFound):
		key = "changed"
	default:
		slog.Error("failed to manage tool categories", "error", err)
		key = "failed"
	}
	ginx.WriteJSON(ctx, ginx.ErrorMessage(locales.Get("tool_category."+key)))
}
