## ============================================================================
## st_theme.rpy — SillyTavern 风格的界面样式与配色
## ============================================================================
## 深灰底、绿色强调色、紧凑圆角按钮与气泡；供聊天界面与各面板统一样式。
## ============================================================================

init offset = -12

style st_top_button is button:
    background Frame("ui/rounded_chip.png", 12, 12)
    hover_background Frame("ui/rounded_chip_hover.png", 12, 12)
    insensitive_background Frame("ui/rounded_chip.png", 12, 12)
    padding (16, 8)
    xminimum 0
    yminimum 0

style st_top_button_text is button_text:
    color "#c8c8c8"
    hover_color "#ffffff"
    insensitive_color "#5c5c5c"
    size 19
    yalign 0.5

style st_action_button is button:
    background Frame("ui/rounded_chip.png", 10, 10)
    hover_background Frame("ui/rounded_chip_hover.png", 10, 10)
    padding (11, 5)
    xminimum 0
    yminimum 0

style st_action_button_text is button_text:
    color "#b8b8b8"
    hover_color "#ffffff"
    size 16
    yalign 0.5

style st_danger_button is st_action_button:
    background Frame("ui/rounded_chip_danger.png", 10, 10)
    hover_background Frame("ui/rounded_chip_danger_hover.png", 10, 10)

style st_danger_button_text is st_action_button_text:
    color "#e57373"
    hover_color "#ffb4b4"

## 极简文字按钮：用于顶栏导航、消息操作行等（无背景胶囊，低对比、悬停高亮）
style st_ghost_button is button:
    background None
    hover_background None
    insensitive_background None
    padding (11, 6)
    xminimum 0
    yminimum 0

style st_ghost_button_text is button_text:
    color "#9a9a9a"
    hover_color "#ffffff"
    insensitive_color "#4c4c4c"
    size 16
    yalign 0.5

style st_link_button is button:
    background None
    hover_background None
    insensitive_background None
    padding (6, 2)
    xminimum 0
    yminimum 0

style st_link_button_text is button_text:
    color "#7c7c7c"
    hover_color "#ffffff"
    insensitive_color "#464646"
    size 14
    yalign 0.5

style st_link_danger_button is st_link_button

style st_link_danger_button_text is st_link_button_text:
    color "#b96a6a"
    hover_color "#ff9b9b"

style st_send_button is button:
    background Frame("ui/rounded_accent.png", 12, 12)
    hover_background Frame("ui/rounded_accent_hover.png", 12, 12)
    insensitive_background Frame("ui/rounded_chip.png", 12, 12)
    padding (26, 12)
    xminimum 112
    yminimum 62

style st_send_button_text is button_text:
    color "#0f1a12"
    hover_color "#0b140e"
    insensitive_color "#6b6b6b"
    size 22
    bold True
    xalign 0.5
    yalign 0.5

style st_avatar_text is text:
    color "#ffffff"
    size 19
    bold True

style st_stop_button is st_send_button:
    background Frame("ui/rounded_chip_danger.png", 12, 12)
    hover_background Frame("ui/rounded_chip_danger_hover.png", 12, 12)
    insensitive_background Frame("ui/rounded_chip.png", 12, 12)

style st_stop_button_text is st_send_button_text:
    color "#ffd9d9"
    hover_color "#ffffff"
    insensitive_color "#6b6b6b"

style st_ai_bubble is frame:
    background Frame("ui/rounded_bubble_ai.png", 16, 16)
    xpadding 18
    ypadding 13

style st_user_bubble is frame:
    background Frame("ui/rounded_bubble_user.png", 16, 16)
    xpadding 18
    ypadding 13

## 其余面板统一使用的圆角表面（可在 screen 中直接引用）
style st_panel_frame is frame:
    background Frame("ui/rounded_panel.png", 16, 16)
    xpadding 26
    ypadding 22

## 输入框点击聚焦用的透明按钮（点击整块区域把焦点切到对应输入框）
style st_input_focus_button is button:
    background None
    hover_background None
    insensitive_background None
    padding (0, 0)
    xminimum 0
    yminimum 0

init offset = 0
