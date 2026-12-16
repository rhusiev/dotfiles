alias update-grub="sudo grub2-mkconfig -o /etc/grub2.cfg && sudo grub2-mkconfig -o /etc/grub2-efi.cfg && sudo grub2-mkconfig -o /boot/grub2/grub.cfg"
update() {
    local SESSION_NAME="system_update_$RANDOM"
    local FLATPAK_COMMAND="flatpak --user update -y && uv tool upgrade --all && flatpak uninstall --system --unused -y && flatpak uninstall --user --unused -y && tldr --update"
    local PKG_COMMAND="sudo dnf update -y"
    local SERVER_COMMAND="ssh -t -i ~/.ssh/Servers/netcup/id_ed25519 rad1serv@152.53.103.70 'sudo apt update -y && sudo apt upgrade -y && cd ~/stuff/ && docker compose down && docker compose pull && docker compose up -d && cd ~/newsense/ && docker compose down && docker compose pull && docker compose -f docker-compose.yml -f docker-compose.proxy.yml up -d && sudo reboot'"

    local do_local=1 do_server=0
    while [ $# -gt 0 ]; do
        case "$1" in
            -s|--server)      do_local=1; do_server=1 ;;
            -S|--server-only) do_local=0; do_server=1 ;;
            -h|--help)
                echo "Usage: update [-s|--server | -S|--server-only]"
                echo "  (no flag)            update this machine (flatpak/uv/tldr + dnf)"
                echo "  -s, --server         also update the netcup server over ssh"
                echo "  -S, --server-only    update only the netcup server, no local updates"
                return 0
                ;;
            *)
                echo "update: unknown option '$1' (try 'update --help')"
                return 1
                ;;
        esac
        shift
    done

    local -a commands
    [ $do_local -eq 1 ] && commands+=("$FLATPAK_COMMAND" "$PKG_COMMAND")
    [ $do_server -eq 1 ] && commands+=("$SERVER_COMMAND")

    # Run each command in its own pane: the first one in a fresh pane,
    # every following one in a horizontal split of the previous.
    local pane
    if [ -z "$TMUX" ]; then
        # Not in tmux, create new session and use its only pane
        tmux new-session -d -s "$SESSION_NAME"
        pane=$(tmux list-panes -t "$SESSION_NAME:" -F '#{pane_id}' | head -n 1)
    else
        # Already in tmux, split the pane this ran from ($TMUX_PANE), which is
        # not necessarily the session's active pane
        pane=$(tmux split-window -v -t "$TMUX_PANE" -P -F '#{pane_id}')
    fi

    tmux send -t "$pane" "${commands[1]}" C-m
    local i
    for (( i = 2; i <= ${#commands[@]}; i++ )); do
        pane=$(tmux split-window -h -t "$pane" -P -F '#{pane_id}')
        tmux send -t "$pane" "${commands[i]}" C-m
    done

    if [ -z "$TMUX" ]; then
        tmux select-layout -t "$SESSION_NAME:" even-horizontal
        tmux -2 attach-session -t "$SESSION_NAME"
    fi
}

mkv2p4() {
    name=$1
    name=${name%.*}
    ffmpeg -i $name.mkv -c copy $name.mp4
}

fakewatch () { while true; do DATE=$(date); RESULT=$(${@}); clear; echo "$DATE"; echo "$RESULT"; sleep 5; done; }

alias bat="bat --theme ansi"
alias ls="lsd -1 -L"
alias ll="ls -l"
alias la="ls -lA"
alias rm='echo "Not trash?"; echo; echo "Add backslash to remove permanently"; false'
alias ff="fastfetch -s title:separator:terminal:shell:memory:swap:uptime:colors -l fedora_small"
alias fastfetch="fastfetch -s title:separator:os:host:kernel:terminal:shell:display:cpu:gpu:memory:swap:theme:localip:uptime:colors"

J_IGNORE=(
  ".git"
  "node_modules"
  "packages"
  "target"
  "__pycache__"
  "venv"
  ".venv"
  "gradle-home/"
  ".bare"
  ".cache/"
  "bin/"
)
if [[ $OSTYPE == darwin* ]]; then
  J_IGNORE+=(".local" "Library" ".espressif" ".codex" ".claude" ".copilot")
  J_DEFAULT=("$HOME")
else
  J_IGNORE+=("qmk_config" "simulators/" "fdroid/" "SteamLibrary" "FamilyStorage" "fdroiddata" "home-bulk" "grass-maps-worktrees" "craft-review" "gm-review-snapshots" "t-0026-evidence" ".Trash-1000")
  J_DEFAULT=("/hdd" "/ssd" "$HOME/.ssh/Servers" "$HOME/dotfiles/")
fi
j() {
  local start_dirs selected_dir
  local fd_exclude_opts=()

  if [[ -n "$1" ]]; then
    start_dirs=("$1")
  else
    start_dirs=("${J_DEFAULT[@]}")
  fi

  for pattern in "${J_IGNORE[@]}"; do
    fd_exclude_opts+=(--exclude "$pattern")
  done

  selected_dir=$( \
    fd "${fd_exclude_opts[@]}" --type d --hidden --absolute-path . "${start_dirs[@]}" | \
    fzf --height 40% --layout=reverse --border \
        --preview 'ls -ap --color=always {}' \
        --query="$2" --select-1 --exit-0 \
  )

  if [[ -n "$selected_dir" ]]; then
    cd "$selected_dir"
  else
    return 1
  fi
}
j-analyze() {
  local script_path="$HOME/dotfiles/scripts/j-analyze.py"

  if [[ ! -f "$script_path" ]]; then
    echo "Error: Analysis script not found at '$script_path'"
    return 1
  fi
  
  local start_args=()
  local ignore_args=()

  for d in "${J_DEFAULT[@]}"; do
    start_args+=(--start-dir "$d")
  done

  for i in "${J_IGNORE[@]}"; do
    ignore_args+=(--ignore "$i")
  done

  "$script_path" "${start_args[@]}" "${ignore_args[@]}" "$@"
}

alias glog="git log --graph --oneline"
alias gu="~/dotfiles/scripts/backup/sync-repo.sh conspectus && ~/dotfiles/scripts/backup/sync-repo.sh dotfiles"
alias cs="~/dotfiles/scripts/backup/sync-repo.sh conspectus"
alias ґіт="git"

d() {
    all_args=${@:1}
    nohup bash -c "$all_args" &>/dev/null & disown
}
[[ $OSTYPE == darwin* ]] && OPEN_CMD="open" || OPEN_CMD="xdg-open"
o() {
    all_args=${@:1}
    nohup $OPEN_CMD "$all_args" &>/dev/null & disown
}

alias license="cp ~/Templates/LICENSE.md ."

alias aocproj="cargo init && mkdir src/bin && cp $HOME/Templates/aoc_rust/gitignore .gitignore && \\rm src/main.rs && cp $HOME/Templates/aoc_rust/first.rs src/bin/first.rs"
alias aocsec="cp src/bin/first.rs src/bin/second.rs"

alias pyproj="cp ~/Templates/python_template/.* . && cp ~/Templates/python_template/* ."
alias penv='eval $(poetry env activate)'
alias da='deactivate'

alias clang++="clang++ -Wall -pedantic -Werror=vla"
alias cppbuild="podman build -f project.Dockerfile . -t"
alias cppcompile="setarch `uname -m` -R podman run --rm -ti -v .:/app/project:z" # setarch... to disable aslr for sanitizers
alias cppproj="cp $HOME/Templates/cpp_template/* . -r && mv gitignore .gitignore && mkdir src; mkdir include"
alias cppargs="cp $HOME/Templates/cpp_args/args.cpp src/ && cp $HOME/Templates/cpp_args/args.hpp include/"
cpprun() {
    container=$1
    args=${@:2}
    podman run --rm -ti --entrypoint=/bin/bash -v $(pwd):/app/project:z $container -c "$args"
}
cpplsp() {
    sed -i "s/\\/app\\/project/$(echo ${PWD} | sed 's/\//\\\//g')/g" cmake-build-debug/compile_commands.json && cp cmake-build-debug/compile_commands.json .
}

alias v="nvim -u ~/.config/nvim/init_code.lua"
alias vb="nvim -u ~/.config/nvim/init_bigfile.lua"
alias lvim="nvim -u ~/.config/nvim/init_latex.lua"
alias jvim="nvim -u ~/.config/nvim/init_jupyter.lua"
# alias dvim="konsole -e nvim -u ~/.config/nvim/init_code.lua"
alias dvim="kitty --detach sh -c 'nvim -u ~/.config/nvim/init_code.lua'"
alias convim="nvim -u ~/.config/nvim/init_code.lua ~/.config/nvim/init_code.lua +'cd $HOME/.config/nvim'"
alias zshrc="nvim -u ~/.config/nvim/init_code.lua ~/.config/zsh/.zshrc +'cd $HOME/.config/zsh'"

claudego() { (source ~/dotfiles/scripts/claude-opencode-go && claude "$@") }

alias pls='sudo "/bin/bash" -c "$(fc -ln -1)"'
alias novideo="__NV_PRIME_RENDER_OFFLOAD=1 __VK_LAYER_NV_optimus=NVIDIA_only __GLX_VENDOR_LIBRARY_NAME=nvidia"



# java
# alias jproj="mvn archetype:generate -DgroupId=nl.r1a -DarchetypeArtifactId=maven-archetype-quickstart -DarchetypeVersion=1.4 -DinteractiveMode=true -Dversion=0.1"
# alias cdj="cd src/main/java/nl/r1a/"
# alias cdjb="cd ../../../../../"
# alias jrun="java -cp target/classes/"
# alias jcc="mvn compile -f ../../../../.."
# export jp="src/main/java/nl/r1a/"
# function spring_project() {
#     echo "Creating spring project $1"
#     mkdir $1
#     cd $1
#     spring init --java-version=17 --packaging=jar --group-id=nl.r1a --build=maven --artifact-id=$1 -x -n $1
#     cd ..
# }
# alias sproj="spring_project"
# path+=~/dotfiles/scripts/spring/bin
# fpath+=~/dotfiles/scripts/spring/shell-completion/zsh
# # The next line updates PATH for the Google Cloud SDK.
# if [ -f '/home/rad1an/google-cloud-sdk/path.zsh.inc' ]; then . '/home/rad1an/google-cloud-sdk/path.zsh.inc'; fi
# # The next line enables shell command completion for gcloud.
# if [ -f '/home/rad1an/google-cloud-sdk/completion.zsh.inc' ]; then . '/home/rad1an/google-cloud-sdk/completion.zsh.inc'; fi

