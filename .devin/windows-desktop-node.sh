# Match the desktop package's engine floor.
desktop_node_supported() {
  "${1:-node}" -e 'if (process.version.includes("-")) process.exit(1); const [major, minor, patch] = process.versions.node.split(".").map(Number); process.exit(major === 22 && (minor > 22 || minor === 22 && patch >= 2) || major === 24 && minor >= 15 || major >= 26 ? 0 : 1)'
}

refresh_desktop_node_path() {
  local windows_dir node_dir
  hash -r
  if ! desktop_node_supported && command -v powershell.exe >/dev/null 2>&1; then
    while IFS= read -r windows_dir; do
      node_dir=$(cygpath -u "${windows_dir%$'\r'}") || continue
      if [ -x "$node_dir/node.exe" ] && desktop_node_supported "$node_dir/node.exe"; then
        export PATH="$node_dir:$PATH"
        hash -r
        break
      fi
    done < <(powershell.exe -NoProfile -NonInteractive -Command 'foreach ($scope in "Machine", "User") { [Environment]::GetEnvironmentVariable("Path", $scope) -split ";" | Where-Object { $_ } | ForEach-Object { [Environment]::ExpandEnvironmentVariables($_) } }')
  fi
}

select_desktop_node() {
  refresh_desktop_node_path
  desktop_node_supported || {
    echo "Desktop requires Node 22.22.2+, 24.15.0+, or 26+ on supported release lines; restart the shell after upgrading." >&2
    return 1
  }
}
