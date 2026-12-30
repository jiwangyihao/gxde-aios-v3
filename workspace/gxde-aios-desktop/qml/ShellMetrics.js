.pragma library

// Spacing and typography for desktop content, in logical pixels.
var spaceXS = 4, spaceS = 6, spaceM = 8, spaceL = 12, spaceXL = 16
var radiusS = 4, radiusM = 6, radiusL = 8, radiusXL = 12
var bodySize = 14, smallSize = 12, captionSize = 11, titleSize = 18
var chatFamily = "Noto Sans CJK SC, Source Han Sans SC, WenQuanYi Micro Hei, sans-serif"
var controlHeight = 32, compactHeight = 28, rowHeight = 40, focusWidth = 2, iconSize = 18

// The composer overhangs the reading column by 16 DIP on each side.
function chatReadingWidth(columnWidth) {
    return Math.max(1, Math.min(columnWidth - 64, Math.max(680, Math.min(920, columnWidth * 0.64))))
}
function chatComposerWidth(columnWidth) {
    return Math.min(columnWidth, chatReadingWidth(columnWidth) + 32)
}
