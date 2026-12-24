// Include after the project's parser config (including the TypeScript parser).
export default [{
  files: ["**/core/**/*.{js,ts,tsx}", "**/*.test.{js,ts,tsx}"],
  rules: {
    "no-restricted-imports": ["error", {
      patterns: ["fs", "fs/*", "node:fs", "node:fs/*", "net", "node:net",
        "child_process", "node:child_process", "worker_threads", "node:worker_threads"],
    }],
    "no-restricted-properties": ["error",
      {object: "Date", property: "now"}, {object: "Math", property: "random"},
      {object: "process", property: "env"}, {object: "performance", property: "now"}],
    "no-restricted-globals": ["error", "setTimeout", "setInterval", "fetch",
      "WebSocket", "Worker", "XMLHttpRequest"],
  },
}];
