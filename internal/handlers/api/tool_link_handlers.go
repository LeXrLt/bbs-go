package api

import (
	"errors"
	"log/slog"
	"net/http"

	"bbs-go/internal/models"
	"bbs-go/internal/pkg/common"
	"bbs-go/internal/pkg/errs"
	"bbs-go/internal/pkg/ginx"
	"bbs-go/internal/pkg/idcodec"
	"bbs-go/internal/services"

	"github.com/gin-gonic/gin"
	"gorm.io/gorm"
)

func ToolList(ctx *gin.Context) {
	ctx.Header("Cache-Control", "private, no-store")
	user, err := common.CheckLogin(ctx)
	if err != nil {
		ginx.WriteJSON(ctx, err)
		return
	}
	data, err := services.ListTools(user)
	writeToolResponse(ctx, data, err)
}

func toolPublisher(ctx *gin.Context) *models.User {
	user, err := common.CheckLogin(ctx)
	if err != nil {
		ginx.WriteJSON(ctx, err)
		return nil
	}
	if user.IsForbidden() {
		ginx.WriteJSON(ctx, errs.ForbiddenError())
		return nil
	}
	return user
}

func toolWriter(ctx *gin.Context) *models.User {
	user := toolPublisher(ctx)
	if user == nil {
		return nil
	}
	if ctx.ContentType() != gin.MIMEJSON {
		ginx.WriteHttpStatusJSON(ctx, http.StatusUnsupportedMediaType, services.ErrToolInvalid)
		return nil
	}
	ctx.Request.Body = http.MaxBytesReader(ctx.Writer, ctx.Request.Body, 16<<10)
	return user
}

func ToolCreate(ctx *gin.Context) {
	saveTool(ctx, 0)
}

func ToolUpdate(ctx *gin.Context) {
	id := idcodec.Decode(ctx.Param("id"))
	if id <= 0 {
		writeToolResponse(ctx, nil, services.ErrToolInvalid)
		return
	}
	saveTool(ctx, id)
}

func saveTool(ctx *gin.Context, id int64) {
	user := toolWriter(ctx)
	if user == nil {
		return
	}
	var input services.ToolInput
	if ginx.BindJSON(ctx, &input) != nil {
		writeToolResponse(ctx, nil, services.ErrToolInvalid)
		return
	}
	writeToolResponse(ctx, nil, services.SaveTool(user, id, input))
}

func ToolRemove(ctx *gin.Context) {
	if user := toolWriter(ctx); user != nil {
		writeToolResponse(ctx, nil, services.DeleteTool(user, idcodec.Decode(ctx.Param("id"))))
	}
}

func ToolVisibility(ctx *gin.Context) {
	user := toolWriter(ctx)
	if user == nil {
		return
	}
	var input struct {
		Hidden *bool `json:"hidden"`
	}
	if ginx.BindJSON(ctx, &input) != nil || input.Hidden == nil {
		writeToolResponse(ctx, nil, services.ErrToolInvalid)
		return
	}
	writeToolResponse(ctx, nil, services.SetToolHidden(user, idcodec.Decode(ctx.Param("id")), *input.Hidden))
}

func writeToolResponse(ctx *gin.Context, data any, err error) {
	switch {
	case err == nil:
		ginx.WriteJSON(ctx, data)
	case errors.Is(err, services.ErrToolVersionChanged):
		ginx.WriteHttpStatusJSON(ctx, http.StatusPreconditionFailed, err)
	case errors.Is(err, services.ErrToolCategoryChanged):
		ginx.WriteHttpStatusJSON(ctx, http.StatusConflict, err)
	case errors.Is(err, services.ErrToolInvalid):
		ginx.WriteHttpStatusJSON(ctx, http.StatusBadRequest, err)
	case errors.Is(err, services.ErrToolForbidden):
		ginx.WriteHttpStatusJSON(ctx, http.StatusForbidden, errs.NoPermission())
	case errors.Is(err, gorm.ErrRecordNotFound):
		ginx.WriteHttpStatusJSON(ctx, http.StatusNotFound, ginx.ErrorMessage("tool not found"))
	default:
		slog.Error("tool directory request failed", "error", err)
		ginx.WriteHttpStatusJSON(ctx, http.StatusInternalServerError, ginx.ErrorMessage("tool directory unavailable"))
	}
}
