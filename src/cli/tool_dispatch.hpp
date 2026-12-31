#pragma once

#include <nlohmann/json.hpp>

#include <string>

namespace mixsim::cli {

// Return the JSON manifest describing all registered headless tools and their schemas.
[[nodiscard]] nlohmann::ordered_json list_tools_manifest();

// Dispatch a single tool command and return a tool_envelope JSON response.
[[nodiscard]] nlohmann::ordered_json dispatch_tool(
    const std::string& command,
    const nlohmann::ordered_json& args = nlohmann::ordered_json::object(),
    const std::string& workspace_dir = {},
    bool dry_run = false);

// Run newline-delimited JSON-RPC 2.0 (or simplified request) loop over stdin/stdout.
int run_stdio_server(const std::string& default_workspace_dir = {});

} // namespace mixsim::cli
