package api

import (
	"archive/zip"
	"bytes"
	"encoding/json"
	"errors"
	"io"
	"mime"
	"net/http"
	"net/url"
	"path/filepath"
	"strconv"
	"strings"
	"time"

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
	if site := ctx.GetHeader("Sec-Fetch-Site"); site != "" && site != "same-origin" {
		writeToolResponse(ctx, nil, services.ErrToolForbidden)
		return
	}

	var id int64
	if raw, exists := ctx.Params.Get("id"); exists && raw != "" {
		id = idcodec.Decode(raw)
		if id <= 0 {
			writeToolResponse(ctx, nil, services.ErrToolInvalid)
			return
		}
	}

	var input services.HostedToolInput
	var body []byte
	var err error
	switch {
	case strings.HasPrefix(ctx.ContentType(), "multipart/form-data"):
		input, body, err = readToolFolderUpload(ctx)
	case ctx.ContentType() == "application/zip" || ctx.ContentType() == "application/x-zip-compressed":
		input, err = readToolMetadata(ctx)
		if err == nil {
			input.ArtifactType = services.ToolArtifactBundle
			body, err = io.ReadAll(http.MaxBytesReader(ctx.Writer, ctx.Request.Body, services.MaxToolBundleUploadBytes))
		}
	default:
		if ctx.ContentType() != "application/octet-stream" {
			ginx.WriteHttpStatusJSON(ctx, http.StatusUnsupportedMediaType, services.ErrToolInvalid)
			return
		}
		input, err = readToolMetadata(ctx)
		if err == nil {
			body, err = io.ReadAll(http.MaxBytesReader(ctx.Writer, ctx.Request.Body, services.MaxToolBytes))
		}
	}
	if tooLarge := new(http.MaxBytesError); errors.As(err, &tooLarge) {
		ginx.WriteHttpStatusJSON(ctx, http.StatusRequestEntityTooLarge, services.ErrToolInvalid)
		return
	}
	if err != nil {
		writeToolResponse(ctx, nil, services.ErrToolInvalid)
		return
	}
	writeToolResponse(ctx, nil, services.SaveHostedTool(user, id, input, body))
}

func readToolMetadata(ctx *gin.Context) (services.HostedToolInput, error) {
	header := ctx.GetHeader("X-Tool-Metadata")
	if len(header) > 8192 {
		return services.HostedToolInput{}, services.ErrToolInvalid
	}
	metadata, err := url.PathUnescape(header)
	if err != nil {
		return services.HostedToolInput{}, services.ErrToolInvalid
	}
	var input services.HostedToolInput
	if err := json.Unmarshal([]byte(metadata), &input); err != nil {
		return services.HostedToolInput{}, services.ErrToolInvalid
	}
	return input, nil
}

func readToolFolderUpload(ctx *gin.Context) (services.HostedToolInput, []byte, error) {
	// The limit covers all files and multipart headers. The service applies the
	// stricter compressed and unpacked limits after the temporary ZIP is built.
	ctx.Request.Body = http.MaxBytesReader(ctx.Writer, ctx.Request.Body, services.MaxToolBundleUploadBytes+(1<<20))
	form, err := ctx.MultipartForm()
	if err != nil {
		return services.HostedToolInput{}, nil, err
	}
	metadataValues := form.Value["metadata"]
	pathsValues := form.Value["paths"]
	if len(metadataValues) != 1 || len(pathsValues) != 1 {
		return services.HostedToolInput{}, nil, services.ErrToolInvalid
	}
	var input services.HostedToolInput
	if err := json.Unmarshal([]byte(metadataValues[0]), &input); err != nil {
		return services.HostedToolInput{}, nil, services.ErrToolInvalid
	}
	var paths []string
	if err := json.Unmarshal([]byte(pathsValues[0]), &paths); err != nil {
		return services.HostedToolInput{}, nil, services.ErrToolInvalid
	}
	files := form.File["files"]
	if len(files) == 0 || len(files) != len(paths) || len(files) > services.MaxToolBundleFiles {
		return services.HostedToolInput{}, nil, services.ErrToolInvalid
	}
	input.ArtifactType = services.ToolArtifactBundle
	if input.Filename == "" {
		input.Filename = "tool.zip"
	}

	var archive bytes.Buffer
	zipWriter := zip.NewWriter(&archive)
	var total int64
	for i, header := range files {
		if header.Size <= 0 || header.Size > services.MaxToolBytes {
			return services.HostedToolInput{}, nil, services.ErrToolInvalid
		}
		total += header.Size
		if total > services.MaxToolBundleUnpackedBytes {
			return services.HostedToolInput{}, nil, services.ErrToolInvalid
		}
		entry, err := zipWriter.Create(paths[i])
		if err != nil {
			return services.HostedToolInput{}, nil, services.ErrToolInvalid
		}
		file, err := header.Open()
		if err != nil {
			return services.HostedToolInput{}, nil, services.ErrToolInvalid
		}
		copied, copyErr := io.Copy(entry, io.LimitReader(file, services.MaxToolBytes+1))
		closeErr := file.Close()
		if copyErr != nil || closeErr != nil || copied != header.Size {
			return services.HostedToolInput{}, nil, services.ErrToolInvalid
		}
	}
	if err := zipWriter.Close(); err != nil || archive.Len() > services.MaxToolBundleUploadBytes {
		return services.HostedToolInput{}, nil, services.ErrToolInvalid
	}
	return input, archive.Bytes(), nil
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

func ToolSiteRead(ctx *gin.Context) {
	ctx.Header("Cache-Control", "private, no-store")
	ctx.Header("X-Content-Type-Options", "nosniff")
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
	assetPath, err := url.PathUnescape(ctx.Param("path"))
	if err != nil {
		writeToolResponse(ctx, nil, services.ErrToolInvalid)
		return
	}
	asset, err := services.OpenHostedToolAsset(user, id, version, assetPath)
	if err != nil {
		writeToolResponse(ctx, nil, err)
		return
	}
	defer asset.File.Close()

	contentType := mime.TypeByExtension(filepath.Ext(asset.Name))
	if contentType == "" {
		contentType = "application/octet-stream"
	}
	ctx.Header("Content-Type", contentType)
	if strings.EqualFold(filepath.Ext(asset.Name), ".html") || strings.EqualFold(filepath.Ext(asset.Name), ".htm") {
		ctx.Header("Content-Security-Policy", "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self' data: blob:; media-src 'self' data: blob:; connect-src 'none'; frame-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'self'; sandbox allow-scripts")
	}
	http.ServeContent(ctx.Writer, ctx.Request, asset.Name, time.Time{}, asset.File)
}
