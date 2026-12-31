vim.g.codeium_disable_bindings = 1
vim.g.is_latex = true

require("main")

local plugins = {}
for _, plugin in ipairs(require("plugins")) do
	if not (vim.g.vscode and plugin.dir and string.find(plugin.dir, "pet.nvim")) then
		table.insert(plugins, plugin)
	end
end
for _, plugin in ipairs(require("plugins_latex")) do
	table.insert(plugins, plugin)
end
require("lazy").setup(plugins, {
	ui = {
		border = "rounded",
	},
})

SOURCES = {
	{ name = "luasnip" }, -- For luasnip users.
	-- { name = "obsidian" },
	{ name = "nvim_lsp", priority = 300 },
}

-- Autosave
vim.o.updatetime = 1000 -- Update every 1000 ms
vim.api.nvim_create_autocmd({ "TextChanged", "InsertLeave", "CursorHoldI" }, {
	pattern = "*",
	nested = true,
	callback = function(args)
		local buf = args.buf
		if vim.bo[buf].modified and vim.bo[buf].buftype == "" and vim.api.nvim_buf_get_name(buf) ~= "" then
			vim.cmd("silent! write")
		end
	end,
})

-- Find the local CharacterGenerator template for sheets outside its repo
local function find_character_generator_root(file)
	if file == "" then
		return nil
	end
	local dir = vim.fn.fnamemodify(file, ":p:h")
	while dir ~= "" do
		if vim.fn.filereadable(dir .. "/dndtemplate.sty") == 1 then
			return dir
		end
		local candidate = dir .. "/CharacterGenerator"
		if vim.fn.filereadable(candidate .. "/dndtemplate.sty") == 1 then
			return candidate
		end
		local parent = vim.fn.fnamemodify(dir, ":h")
		if parent == dir then
			break
		end
		dir = parent
	end
	return nil
end

local function set_character_generator_texinputs()
	local root = find_character_generator_root(vim.api.nvim_buf_get_name(0))
	if not root then
		return
	end
	local texinputs = vim.env.TEXINPUTS or ""
	if not string.find(texinputs, root .. "//", 1, true) then
		vim.env.TEXINPUTS = root .. "//:" .. texinputs
	end
end

vim.api.nvim_create_autocmd({ "BufReadPost", "BufNewFile" }, {
	pattern = "*.tex",
	callback = set_character_generator_texinputs,
})

-- Enable md tables
vim.cmd("autocmd FileType markdown silent! TableModeEnable")
vim.cmd("autocmd Filetype pandoc set spell spelllang=")
-- MD
vim.g.table_mode_corner = "|"

-- Latex preview
local sioyek_location = os.getenv("HOME") .. "/dotfiles/scripts/bin/sioyek.AppImage"
local gknapsettings = {
	-- textopdf = 'podman run -i --rm -v .:/app tex pdflatex -jobname "$(basename -s .pdf %outputfile%)" -halt-on-error',
	-- textopdf = "pdflatex -synctex=1 -halt-on-error -interaction=batchmode %docroot%",
	textopdf = "rubber -d --synctex --unsafe %docroot%",
	textopdfbufferasstdin = true,
	mdtopdfviewerlaunch = sioyek_location .. " %outputfile%",
	markdowntopdfviewerlaunch = sioyek_location .. " %outputfile%",
	textopdfviewerlaunch = sioyek_location
		.. " --inverse-search 'nvim -u ~/.config/nvim/init_latex.lua --headless -es --cmd \"lua require('\"'\"'knaphelper'\"'\"').relayjump('\"'\"'%servername%'\"'\"','\"'\"'%1'\"'\"',%2,%3)\"' --new-window %outputfile%",
	textopdfviewerrefresh = "none",
	textopdfforwardjump = sioyek_location
		.. " --inverse-search 'nvim -u ~/.config/nvim/init_latex.lua --headless -es --cmd \"lua require('\"'\"'knaphelper'\"'\"').relayjump('\"'\"'%servername%'\"'\"','\"'\"'%1'\"'\"',%2,%3)\"' --reuse-window --forward-search-file %srcfile% --forward-search-line %line% %outputfile%",
	-- textopdfshorterror = "A=%outputfile% ; LOGFILE=\"${A%.pdf}.log\" ; podman run -i --rm -e A=\"$A\" -e LOGFILE=\"$LOGFILE\" -v .:/app tex rubber-info \"$LOGFILE\" 2>&1 | head -n 1",
	textopdfshorterror = 'A=%outputfile% ; LOGFILE="${A%.pdf}.log" ; rubber-info "$LOGFILE" 2>&1 | head -n 1',
	delay = 100,
}
vim.g.knap_settings = gknapsettings

-- Obsidian
-- require("obsidian").setup({
-- 	dir = "~/Drive/conspectus/Conspectus",
-- 	new_notes_location = "current_dir",
--
-- 	completion = {
-- 		nvim_cmp = true,
-- 		min_chars = 2,
-- 	},
-- 	ui = {
-- 		enable = false,
-- 	},
--
-- 	mappings = {
-- 		["gf"] = {
-- 			action = function()
-- 				return require("obsidian").util.gf_passthrough()
-- 			end,
-- 			opts = { noremap = false, expr = true, buffer = true },
-- 		},
-- 	},
-- })

-- Auto open Oil
if vim.g.start_oil ~= nil then
	vim.api.nvim_create_autocmd("VimEnter", {
		desc = "Open Oil float once when Neovim starts",
		once = true,
		callback = function()
			vim.schedule(function()
				vim.cmd("Oil --float")
			end)
		end,
	})
end

-- Cmp
local cmp = require("cmp")
-- Dark white/gray
vim.cmd("highlight! CmpItemAbbrDeprecated guibg=NONE gui=strikethrough guifg=#d8dee9")
-- Blue
vim.cmd("highlight! CmpItemAbbrMatch guibg=NONE guifg=#81a1c1")
-- Light blue
vim.cmd("highlight! CmpItemKindVariable guibg=NONE guifg=#88c0d0")
-- Red
vim.cmd("highlight! CmpItemKindFunction guibg=NONE guifg=#bf616a")
-- Purple
vim.cmd("highlight! CmpItemMenu guibg=NONE guifg=#b48ead")

local luasnip = require("luasnip")
cmp.setup({
	window = {
		completion = POPUP,
		documentation = POPUP,
	},
	sources = SOURCES,
	mapping = cmp.mapping.preset.insert({
		["<C-Space>"] = cmp.mapping.complete(),
		["<Tab>"] = cmp.mapping(function(fallback)
			if cmp.visible() then
				cmp.select_next_item()
			else
				fallback()
			end
		end, { "i", "s" }),
		["<S-Tab>"] = cmp.mapping(function(fallback)
			if cmp.visible() then
				cmp.select_prev_item()
			elseif luasnip.jumpable(-1) then
				luasnip.jump(-1)
			else
				fallback()
			end
		end, { "i", "s" }),
		["<CR>"] = cmp.mapping.confirm({ select = false }), -- Accept currently selected item. Set `select` to `false` to only confirm explicitly selected items.
	}),
})

-- Use buffer source for `/` and `?` (if you enabled `native_menu`, this won't work anymore).
cmp.setup.cmdline({ "/", "?" }, {
	mapping = cmp.mapping.preset.cmdline(),
	sources = {
		{ name = "buffer" },
	},
})

-- Use cmdline & path source for ':' (if you enabled `native_menu`, this won't work anymore).
cmp.setup.cmdline(":", {
	mapping = cmp.mapping.preset.cmdline(),
	sources = cmp.config.sources({
		{ name = "path" },
	}, {
		{ name = "cmdline" },
	}),
})

vim.defer_fn(function()
	require("keybindings.latex")
end, 0)
