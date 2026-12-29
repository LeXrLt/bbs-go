package api

import (
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"net/url"
	"strconv"

	"bbs-go/internal/pkg/common"
	"bbs-go/internal/pkg/ginx"
	"bbs-go/internal/pkg/idcodec"
	"bbs-go/internal/services"

	"github.com/gin-gonic/gin"
)

// A raw body avoids multipart parsing in the login middleware before the size
// limit is applied. The custom metadata header also rules out plain form posts.
func ToolHTMLSave(ctx *gin.Context) {
	user := toolPublisher(ctx)
	if user == nil {
		return
	}
	if ctx.ContentType() != "application/octet-stream" {
		ginx.WriteHttpStatusJSON(ctx, http.StatusUnsupportedMediaType, services.ErrToolInvalid)
		return
	}
	if site := ctx.GetHeader("Sec-Fetch-Site"); site != "" && site != "same-origin" {
		writeToolResponse(ctx, nil, services.ErrToolForbidden)
		return
	}
	var id int64
	if raw, exists := ctx.Params.Get("id"); exists {
		id = idcodec.Decode(raw)
		if id <= 0 {
			writeToolResponse(ctx, nil, services.ErrToolInvalid)
			return
		}
	}
	header := ctx.GetHeader("X-Tool-Metadata")
	if len(header) > 8192 {
		writeToolResponse(ctx, nil, services.ErrToolInvalid)
		return
	}
	metadata, err := url.PathUnescape(header)
	var input services.HostedToolInput
	if err != nil || json.Unmarshal([]byte(metadata), &input) != nil {
		writeToolResponse(ctx, nil, services.ErrToolInvalid)
		return
	}
	body, err := io.ReadAll(http.MaxBytesReader(ctx.Writer, ctx.Request.Body, services.MaxToolBytes))
	var tooLarge *http.MaxBytesError
	if errors.As(err, &tooLarge) {
		ginx.WriteHttpStatusJSON(ctx, http.StatusRequestEntityTooLarge, services.ErrToolInvalid)
		return
	}
	if err != nil {
		writeToolResponse(ctx, nil, services.ErrToolInvalid)
		return
	}
	writeToolResponse(ctx, nil, services.SaveHostedTool(user, id, input, body))
}

func ToolHTMLRead(ctx *gin.Context) {
	// The bytes are data for the sandbox, never a navigable HTML response.
	ctx.Header("Cache-Control", "private, no-store")
	ctx.Header("X-Content-Type-Options", "nosniff")
	ctx.Header("Content-Security-Policy", "default-src 'none'; sandbox; frame-ancestors 'none'")
	ctx.Header("Cross-Origin-Resource-Policy", "same-origin")
	user, err := common.CheckLogin(ctx)
	if err != nil {
		ginx.WriteJSON(ctx, err)
		return
	}
	id := idcodec.Decode(ctx.Param("id"))
	version, err := strconv.ParseInt(ctx.DefaultQuery("version", "0"), 10, 64)
	if id <= 0 || err != nil || version < 0 {
		writeToolResponse(ctx, nil, services.ErrToolInvalid)
		return
	}
	data, err := services.ReadHostedTool(user, id, version)
	writeToolResponse(ctx, data, err)
}
