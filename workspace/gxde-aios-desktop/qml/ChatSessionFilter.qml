import QtQml
import QtQml.Models

SortFilterProxyModel {
    id: root
    property string query: ""
    property string workspaceId: ""
    property bool showArchived: false
    sorters: [RoleSorter { roleName: "pinRank" }, RoleSorter { roleName: "workspaceId" },
              RoleSorter { roleName: "manualRank" }]
    filters: [FunctionFilter {
        component RoleData: QtObject {
            property string title
            property string cwd
            property string workspaceId
            property bool archived
        }
        function filter(data: RoleData): bool {
            const query = root.query.trim().toLocaleLowerCase()
            return (root.showArchived || !data.archived)
                   && (!root.workspaceId || data.workspaceId === root.workspaceId)
                   && (!query || data.title.toLocaleLowerCase().includes(query)
                       || data.cwd.toLocaleLowerCase().includes(query))
        }
    }]
    onQueryChanged: invalidate()
    onWorkspaceIdChanged: invalidate()
    onShowArchivedChanged: invalidate()
}
