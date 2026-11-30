#include "mcp/mcp.h"
#include <stdio.h>
#include <stdlib.h>

int main(int argc, char **argv) {
    if (argc != 4) return 2;
    cbm_mcp_server_t *server = cbm_mcp_server_new(argv[1]);
    if (!server) return 3;
    cbm_mcp_server_set_project(server, argv[2]);
    char *response = cbm_mcp_handle_tool(server, "search_graph", argv[3]);
    if (response) puts(response);
    int rc = response ? 0 : 4;
    free(response);
    cbm_mcp_server_free(server);
    return rc;
}
