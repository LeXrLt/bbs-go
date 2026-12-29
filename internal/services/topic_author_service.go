package services

import (
	"bbs-go/internal/models"
	"bbs-go/internal/models/constants"

	"github.com/mlogclub/simple/sqls"
)

func (s *topicService) GetCategoryAuthors(categoryId int64, roleName string) ([]models.User, error) {
	users := make([]models.User, 0)
	cnd := sqls.NewCnd().Eq("status", constants.StatusOk)
	if categoryId == constants.CategoryIdNewest {
		applyTopicRoleNameFilter(cnd, roleName)
	} else {
		categoryIds := CategoryService.GetCategoryIdsForList(categoryId)
		if len(categoryIds) == 0 {
			return users, nil
		}
		cnd.In("category_id", categoryIds)
	}
	authors := cnd.Build(sqls.DB().Model(&models.Topic{}).Select("user_id"))
	err := sqls.DB().Model(&models.User{}).
		Where("status = ? AND id IN (?)", constants.StatusOk, authors).
		Order("nickname ASC").Order("id ASC").Find(&users).Error
	return users, err
}
