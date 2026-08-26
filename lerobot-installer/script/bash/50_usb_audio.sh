# ===== USBオーディオ出力の自動選択 =====
# PulseAudio / PipeWire互換。USB sinkを自動検出して既定出力へ設定する。
# ~/.bashrc へ管理ブロックとして追記する。
#
# このファイルは固有フラグメントとして install_*.py が連結して使用する。
# 単体では実行しない。

# ===== USBオーディオ出力の自動選択（PulseAudio / PipeWire互換） =====
# USBスピーカー名を固定せず、pactlからUSB接続のsinkを自動検出する。
# 複数のUSBオーディオ出力がある場合は、必要に応じて ~/.bashrc の
# このブロックより前に以下を設定する。
#   export USB_AUDIO_SINK_PATTERN='C-Media|Jabra|USB Audio'
# 音声確認を無効化する場合:
#   export USB_AUDIO_WARMUP=0
sudo apt-get install -y pulseaudio-utils speech-dispatcher

BASHRC_FILE="$HOME/.bashrc"
USB_AUDIO_BEGIN='# >>> lerobot USB audio auto-select >>>'
USB_AUDIO_END='# <<< lerobot USB audio auto-select <<<'
touch "$BASHRC_FILE"

# 再実行時は既存の管理ブロックを置換する。
# 以前の固定デバイス名による設定とwarmup行も削除する。
BASHRC_TMP="$(mktemp)"
awk -v begin="$USB_AUDIO_BEGIN" -v end="$USB_AUDIO_END" '
  $0 == begin { skip = 1; next }
  $0 == end   { skip = 0; next }
  skip        { next }
  /^[[:space:]]*pactl[[:space:]]+set-default-sink[[:space:]]+alsa_output\.usb-/ { next }
  /^[[:space:]]*spd-say[[:space:]]+.*warmup record/ { next }
  { print }
' "$BASHRC_FILE" > "$BASHRC_TMP"
cat "$BASHRC_TMP" > "$BASHRC_FILE"
rm -f "$BASHRC_TMP"

cat >> "$BASHRC_FILE" <<'BASHRC'
# >>> lerobot USB audio auto-select >>>
# PulseAudioとPipeWireのpactl互換レイヤーの両方に対応する。
# 複数のUSB sinkがある場合は、正規表現で優先デバイスを指定できる。
#   export USB_AUDIO_SINK_PATTERN='C-Media|Jabra|USB Audio'
# 音声確認を無効化する場合:
#   export USB_AUDIO_WARMUP=0

_lerobot_find_usb_sink() {
    local sink=""
    local sink_list=""

    sink_list="$(pactl list short sinks 2>/dev/null || true)"
    [[ -n "$sink_list" ]] || return 1

    # 明示したパターンを最優先する。
    if [[ -n "${USB_AUDIO_SINK_PATTERN:-}" ]]; then
        sink="$(
            printf '%s\n' "$sink_list" |
                awk -v pattern="$USB_AUDIO_SINK_PATTERN" '
                    BEGIN { pattern = tolower(pattern) }
                    tolower($2) ~ pattern && $NF == "RUNNING" { print $2; exit }
                '
        )"
        if [[ -z "$sink" ]]; then
            sink="$(
                printf '%s\n' "$sink_list" |
                    awk -v pattern="$USB_AUDIO_SINK_PATTERN" '
                        BEGIN { pattern = tolower(pattern) }
                        tolower($2) ~ pattern { print $2; exit }
                    '
            )"
        fi
    fi

    # 一般的なALSA USB sink名。まずRUNNING中のデバイスを優先する。
    if [[ -z "$sink" ]]; then
        sink="$(
            printf '%s\n' "$sink_list" |
                awk '$2 ~ /^alsa_output\.usb-/ && $NF == "RUNNING" { print $2; exit }'
        )"
    fi
    if [[ -z "$sink" ]]; then
        sink="$(
            printf '%s\n' "$sink_list" |
                awk '$2 ~ /^alsa_output\.usb-/ { print $2; exit }'
        )"
    fi

    # sink名にusbが入らない実装向けに、device.busプロパティも確認する。
    if [[ -z "$sink" ]]; then
        sink="$(
            pactl list sinks 2>/dev/null |
                awk '
                    /^Sink #[0-9]+/ {
                        name = ""
                        is_usb = 0
                    }
                    /^[[:space:]]*Name:[[:space:]]+/ {
                        name = $2
                    }
                    /device\.bus[[:space:]]*=[[:space:]]*"usb"/ {
                        is_usb = 1
                    }
                    is_usb && name != "" {
                        print name
                        exit
                    }
                '
        )"
    fi

    [[ -n "$sink" ]] || return 1
    printf '%s\n' "$sink"
}

select_usb_audio_sink() {
    [[ "${USB_AUDIO_AUTOSELECT:-1}" != "0" ]] || return 0
    command -v pactl >/dev/null 2>&1 || return 0

    local attempt=""
    local sink=""
    local current_sink=""
    local sink_input=""
    local changed=0

    # GUIログイン直後など、音声サーバーの起動を少し待つ。
    for attempt in {1..20}; do
        if pactl info >/dev/null 2>&1; then
            break
        fi
        sleep 0.25
    done
    pactl info >/dev/null 2>&1 || return 0

    sink="$(_lerobot_find_usb_sink || true)"
    [[ -n "$sink" ]] || return 0

    current_sink="$(pactl get-default-sink 2>/dev/null || true)"
    if [[ -z "$current_sink" ]]; then
        current_sink="$(
            pactl info 2>/dev/null |
                sed -n 's/^Default Sink:[[:space:]]*//p' |
                head -n 1
        )"
    fi

    if [[ "$current_sink" != "$sink" ]]; then
        pactl set-default-sink "$sink" >/dev/null 2>&1 || return 0
        changed=1
    fi

    # 既に再生中のストリームも、新しいUSB sinkへ移動する。
    while read -r sink_input _; do
        [[ "$sink_input" =~ ^[0-9]+$ ]] || continue
        pactl move-sink-input "$sink_input" "$sink" >/dev/null 2>&1 || true
    done < <(pactl list short sink-inputs 2>/dev/null || true)

    # 既定sinkを変更したときだけ音声確認する。端末を開くたびには発声しない。
    if (( changed )) && [[ "${USB_AUDIO_WARMUP:-1}" != "0" ]] && command -v spd-say >/dev/null 2>&1; then
        timeout 8s spd-say -w "${USB_AUDIO_WARMUP_TEXT:-warmup record}" \
            >/dev/null 2>&1 || true
    fi

    if [[ "${USB_AUDIO_VERBOSE:-0}" == "1" ]]; then
        printf 'USB audio default sink: %s\n' "$sink"
    fi
}

select_usb_audio_sink
# <<< lerobot USB audio auto-select <<<
BASHRC

# インストール直後にも、追加したブロックだけを読み込んで適用する。
USB_AUDIO_SNIPPET="$(mktemp)"
awk -v begin="$USB_AUDIO_BEGIN" -v end="$USB_AUDIO_END" '
  $0 == begin { copy = 1 }
  copy        { print }
  $0 == end   { exit }
' "$BASHRC_FILE" > "$USB_AUDIO_SNIPPET"
# shellcheck disable=SC1090
source "$USB_AUDIO_SNIPPET" || true
rm -f "$USB_AUDIO_SNIPPET"

echo "USB audio auto-selectを $BASHRC_FILE に追加しました。"

