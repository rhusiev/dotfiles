module.exports = {
  forbidden: [{
    name: "no-host-from-core",
    severity: "error",
    from: {path: "(^|/)core/"},
    to: {path: "(^|/)adapters/|^(node:)?(fs|net|child_process|worker_threads)(/|$)"},
  }],
};
