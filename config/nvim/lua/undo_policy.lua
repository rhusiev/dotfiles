local sensitive_patterns = {
	"*/secrets.lua",
	"*/.env",
	"*/.env.*",
	"*.env",
	"*secret*",
	"*credential*",
	"*token*",
	"*password*",
	"*.pem",
	"*.key",
	"*.gpg",
	"*.asc",
	"*.jks",
	"*/config/backup/*",
	"*/.ssh/*",
	"*/Backups/*",
	"*/ai-guides/*",
}

vim.api.nvim_create_augroup("UndoPolicy", { clear = true })

vim.api.nvim_create_autocmd({ "BufReadPre", "BufNewFile" }, {
	group = "UndoPolicy",
	pattern = sensitive_patterns,
	callback = function()
		vim.bo.undofile = false
		vim.bo.swapfile = false
	end,
})
