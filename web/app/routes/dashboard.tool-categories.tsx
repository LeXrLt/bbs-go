import {
  DashboardDataPage,
  type DashboardDataPageConfig,
} from "@/components/dashboard/data"
import * as dashboardData from "@/components/dashboard/data/dashboard-data-route-utils"
import { PERMISSIONS } from "@/lib/auth/permissions.generated"
import { useI18n } from "@/lib/i18n/provider"

export default function DashboardToolCategoriesRoute() {
  const { t } = useI18n()
  const permission = PERMISSIONS.DASHBOARD_TOOL_MANAGE
  const name = {
    name: "name",
    label: t("dashboard.pages.toolCategories.name"),
    required: true,
  }
  const config: DashboardDataPageConfig = {
    title: dashboardData.title(t, "toolCategories"),
    description: dashboardData.desc(t, "toolCategories"),
    listEndpoint: "/api/admin/tool-category/list",
    listResult: "array",
    viewPermission: permission,
    createEndpoint: "/api/admin/tool-category/create",
    createPermission: permission,
    updateEndpoint: "/api/admin/tool-category/update",
    updatePermission: permission,
    deleteEndpoint: "/api/admin/tool-category/delete",
    deletePermission: permission,
    deleteMode: "formId",
    canDelete: (record) => record.toolCount === 0,
    sortEndpoint: "/api/admin/tool-category/update_sort",
    sortPermission: permission,
    columns: [
      { key: "sortNo", label: dashboardData.label(t, "sortNo") },
      { key: "name", label: name.label, className: "font-medium" },
      { key: "toolCount", label: t("dashboard.pages.toolCategories.count") },
      {
        key: "status",
        label: dashboardData.label(t, "status"),
        render: (record) => dashboardData.disabledStatusCell(t, record.status),
      },
    ],
    formDescription: t("dashboard.pages.toolCategories.formHint"),
    createFormFields: [name],
    formFields: [
      name,
      {
        name: "status",
        label: dashboardData.label(t, "status"),
        type: "select",
        required: true,
        options: dashboardData.enabledDisabledOptions(t),
      },
    ],
  }

  return (
    <div className="min-w-0 [&_table]:min-w-[580px]">
      <p className="px-4 pt-4 text-sm leading-6 text-muted-foreground md:px-6 md:pt-6">
        {config.description}
      </p>
      <DashboardDataPage config={config} />
    </div>
  )
}
