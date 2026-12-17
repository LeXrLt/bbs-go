package api

import (
	"bbs-go/internal/permissions"
	"bbs-go/internal/pkg/common"
	"bbs-go/internal/pkg/errs"
	"bbs-go/internal/pkg/ginx"
	"bbs-go/internal/services"
	"encoding/json"
	"errors"
	"io"
	"log/slog"
	"net/http"

	"github.com/gin-gonic/gin"
)

func truthError(ctx *gin.Context, err error) {
	switch {
	case errors.Is(err, services.ErrTruthInvalid):
		ginx.WriteHttpStatusJSON(ctx, http.StatusBadRequest, err)
	case errors.Is(err, services.ErrTruthConflict):
		ginx.WriteHttpStatusJSON(ctx, http.StatusConflict, err)
	default:
		slog.Error("Truth Social storage error", "error", err)
		ginx.WriteHttpStatusJSON(ctx, http.StatusInternalServerError, ginx.ErrorMessage("Truth Social storage unavailable"))
	}
}

func TruthFeed(ctx *gin.Context) {
	ctx.Header("Cache-Control", "private, no-store")
	if _, err := common.CheckLogin(ctx); err != nil {
		ginx.WriteJSON(ctx, errs.NotLogin())
		return
	}
	page, err := services.TruthList(ctx.Query("end"), ctx.Query("cursor"))
	if err != nil {
		truthError(ctx, err)
		return
	}
	ginx.WriteJSON(ctx, page)
}

func TruthIngest(ctx *gin.Context) {
	user, err := common.CheckLogin(ctx)
	if err != nil {
		ginx.WriteJSON(ctx, errs.NotLogin())
		return
	}
	if !services.PermissionService.HasPermission(user, permissions.PermissionTruthIngest.Code) {
		ginx.WriteJSON(ctx, errs.NoPermission())
		return
	}
	if ctx.ContentType() != "application/json" {
		ginx.WriteHttpStatusJSON(ctx, http.StatusUnsupportedMediaType, ginx.ErrorMessage("expected application/json"))
		return
	}
	var p services.TruthDelivery
	dec := json.NewDecoder(http.MaxBytesReader(ctx.Writer, ctx.Request.Body, 256<<10))
	dec.DisallowUnknownFields()
	err = dec.Decode(&p)
	if err == nil {
		if tail := dec.Decode(new(any)); tail != io.EOF {
			err = services.ErrTruthInvalid
			if tail != nil {
				err = tail
			}
		}
	}
	if err != nil {
		var limit *http.MaxBytesError
		if errors.As(err, &limit) {
			ginx.WriteHttpStatusJSON(ctx, http.StatusRequestEntityTooLarge, ginx.ErrorMessage("maximum 256 KiB"))
			return
		}
		truthError(ctx, services.ErrTruthInvalid)
		return
	}
	result, err := services.TruthSave(p)
	if err != nil {
		truthError(ctx, err)
		return
	}
	ginx.WriteJSON(ctx, gin.H{"id": p.ID, "version": p.Version, "result": result})
}
