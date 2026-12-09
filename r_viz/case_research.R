# R figures for structured case research. Inputs are bounded aggregate values.

case_value <- function(value, min = 0, max = Inf) {
  if (!is.numeric(value) || length(value) != 1L || !is.finite(value) || value < min || value > max) {
    stop("invalid numeric value in case chart", call. = FALSE)
  }
  value
}

case_label <- function(value, limit = 180L) {
  if (!is.character(value) || length(value) != 1L || !nzchar(value) || nchar(value) > limit) {
    stop("invalid label in case chart", call. = FALSE)
  }
  value
}

case_heatmap_data <- function(payload) {
  axis <- function(values) {
    if (!is.list(values) || !length(values) || length(values) > 18L) stop("invalid case heatmap axes", call. = FALSE)
    labels <- vapply(values, case_label, character(1))
    if (anyDuplicated(labels)) stop("duplicate case heatmap labels", call. = FALSE)
    labels
  }
  xs <- axis(payload$xLabels)
  ys <- axis(payload$yLabels)
  if (!is.list(payload$data) || length(payload$data) != length(xs) * length(ys)) {
    stop("incomplete case heatmap matrix", call. = FALSE)
  }
  cells <- do.call(rbind, lapply(payload$data, function(row) data.frame(
    x = factor(case_label(row$x), levels = xs), y = factor(case_label(row$y), levels = rev(ys)),
    value = case_value(row$value, max = 1000000)
  )))
  if (anyNA(cells) || anyDuplicated(cells[c("x", "y")])) stop("invalid case heatmap coordinates", call. = FALSE)
  cells
}

make_case_heatmap_plot <- function(payload) {
  cells <- case_heatmap_data(payload)
  range_max <- case_value(payload$valueMax %||% max(1, cells$value), min = max(1, cells$value), max = 1000000)
  value_label <- case_label(payload$valueLabel %||% "同现诊次数")
  plot <- ggplot(cells, aes(x, y, fill = value)) +
    geom_tile(colour = "white", linewidth = 0.45) +
    scale_fill_gradientn(colours = CASE_HEAT_COLORS, name = value_label, limits = c(0, range_max)) +
    scale_x_discrete(labels = function(x) wrap_chart_text(x, width = 8)) +
    scale_y_discrete(labels = function(x) wrap_chart_text(x, width = 16)) +
    labs(title = payload$title, subtitle = wrap_chart_text(payload$subtitle %||% "", width = 92), x = payload$xLabel, y = payload$yLabel) +
    chart_theme() + theme(panel.grid = element_blank(), axis.text.x = element_text(angle = 45, hjust = 1),
                         legend.position = "right")
  if (nrow(cells) <= 210L) {
    cells$ink <- ifelse(cells$value > range_max * 0.53, "white", "#30343B")
    plot <- plot + geom_text(data = cells, aes(label = value, colour = ink), size = 3, family = PLOT_FONT_FAMILY) +
      scale_colour_identity()
  }
  plot
}

case_rule_data <- function(payload) {
  if (!is.list(payload$data) || !length(payload$data) || length(payload$data) > 80L) {
    stop("case rule plot must contain 1–80 rules", call. = FALSE)
  }
  do.call(rbind, lapply(payload$data, function(row) data.frame(
    label = case_label(row$label, 300L), support = 100 * case_value(row$support, max = 1),
    confidence = 100 * case_value(row$confidence, max = 1),
    count = case_value(row$value, min = 1, max = 1000000), lift = case_value(row$lift, max = 1000000)
  )))
}

CASE_HEAT_COLORS <- c("#e5eff2", "#a2c8d4", "#4c8fa9", "#2f627e", "#213852")
CASE_FLOW_COLORS <- c("#246d79", "#a85a42", "#4a668f", "#97814c", "#6f597e", "#497053", "#9b5980", "#68737c")

case_heatmap_widget <- function(payload, common) {
  cells <- case_heatmap_data(payload)
  range_max <- case_value(payload$valueMax %||% max(1, cells$value), min = max(1, cells$value), max = 1000000)
  value_label <- case_label(payload$valueLabel %||% "同现诊次数")
  common$tooltip$formatter <- htmlwidgets::JS("function(p){return p.name+'\\n'+p.data.metric+'：'+p.value[2];}")
  data <- lapply(seq_len(nrow(cells)), function(i) {
    list(name = paste(cells$y[[i]], cells$x[[i]], sep = " × "), metric = value_label,
         value = c(as.integer(cells$x[[i]]) - 1L, as.integer(cells$y[[i]]) - 1L, cells$value[[i]]))
  })
  scale <- list(min = 0, max = range_max, dimension = 2L, orient = "horizontal", left = "center", bottom = 9,
                itemWidth = 13, itemHeight = 118, inRange = list(color = CASE_HEAT_COLORS), text = c(value_label, "0"))
  if (isTRUE(payload$view3D)) {
    chart <- echarts4r::e_bar_3d(echarts4r::e_charts(cells, x, renderer = "canvas", height = "565px"), y, value)
    axis <- list(type = "category", axisLabel = list(fontSize = 11, interval = 0, margin = 5), nameGap = 15)
    scale$left <- NULL
    scale$bottom <- NULL
    scale$right <- 15
    scale$top <- 6
    scale$text <- c(as.character(range_max), "0")
    options <- c(common, list(
      xAxis3D = c(axis, list(name = payload$xLabel, data = as.list(levels(cells$x)))),
      yAxis3D = c(axis, list(name = payload$yLabel, data = as.list(levels(cells$y)))),
      zAxis3D = list(type = "value", name = value_label, min = 0, max = range_max, splitNumber = 4),
      grid3D = list(boxWidth = 126, boxDepth = 116, boxHeight = 55,
                    axisPointer = list(show = FALSE), light = list(main = list(intensity = .78), ambient = list(intensity = .64)),
                    viewControl = list(distance = 212, alpha = 32, beta = 35, autoRotate = FALSE, minDistance = 120, maxDistance = 480)),
      visualMap = scale,
      series = list(list(type = "bar3D", coordinateSystem = "cartesian3D", shading = "lambert", bevelSize = .14,
                         bevelSmoothness = 2, minHeight = 0, data = data[vapply(data, function(d) d$value[[3L]] > 0, logical(1))]))
    ))
    return(echarts4r::e_list(chart, options))
  }
  echarts4r::e_list(echarts4r::e_charts(renderer = "svg", height = "535px"), c(common, list(
    grid = list(left = "24%", right = 24, top = 24, bottom = 121),
    xAxis = list(type = "category", data = as.list(levels(cells$x)), axisLabel = list(rotate = 35, interval = 0, width = 88, overflow = "truncate")),
    yAxis = list(type = "category", data = as.list(levels(cells$y)), axisLabel = list(width = 115, overflow = "truncate")),
    visualMap = scale, series = list(list(type = "heatmap", data = data))
  )))
}

case_sankey_data <- function(payload) {
  if (!is.list(payload$data) || !length(payload$data) || length(payload$data) > 64L) stop("invalid case flow", call. = FALSE)
  links <- do.call(rbind, lapply(payload$data, function(row) data.frame(
    from = case_label(row$source), to = case_label(row$target), count = case_value(row$value, min = 1, max = 1000000)
  )))
  total <- case_value(payload$total, min = 1, max = 1000000)
  if (sum(links$count) != total || anyDuplicated(links[c("from", "to")]) ||
      length(unique(links$from)) > 8L || length(unique(links$to)) > 8L) stop("inconsistent case flow", call. = FALSE)
  links
}

make_case_sankey_plot <- function(payload) {
  links <- case_sankey_data(payload)
  stage <- function(labels, side) {
    totals <- sort(tapply(links$count, labels, sum), decreasing = TRUE)
    gap <- sum(links$count) * .024
    start <- cumsum(totals + gap) - totals - gap
    data.frame(label = names(totals), count = as.vector(totals), low = start, high = start + totals,
               x = side, colour = CASE_FLOW_COLORS[seq_along(totals)])
  }
  left <- stage(links$from, .32)
  right <- stage(links$to, .68)
  links <- links[order(match(links$from, left$label), match(links$to, right$label)), ]
  left_pos <- setNames(left$low, left$label)
  right_pos <- setNames(right$low, right$label)
  x <- seq(.328, .672, length.out = 38L)
  t <- seq(0, 1, length.out = length(x))
  ease <- t^2 * (3 - 2 * t)
  ribbons <- do.call(rbind, lapply(seq_len(nrow(links)), function(i) {
    row <- links[i, ]
    bottom <- left_pos[[row$from]] * (1 - ease) + right_pos[[row$to]] * ease
    left_pos[[row$from]] <<- left_pos[[row$from]] + row$count
    right_pos[[row$to]] <<- right_pos[[row$to]] + row$count
    data.frame(x = c(x, rev(x)), y = c(bottom, rev(bottom + row$count)), edge = i,
               colour = left$colour[match(row$from, left$label)])
  }))
  nodes <- rbind(left, right)
  ggplot() +
    geom_polygon(data = ribbons, aes(x, y, group = edge, fill = colour), alpha = .34) +
    geom_rect(data = nodes, aes(xmin = x - .008, xmax = x + .008, ymin = low, ymax = high, fill = colour)) +
    geom_text(data = nodes, aes(x = x + ifelse(x < .5, -.018, .018), y = (low + high) / 2,
                               label = paste0(wrap_chart_text(label, 13), "  ·  ", count), hjust = ifelse(x < .5, 1, 0)),
              family = PLOT_FONT_FAMILY, size = 3.1, colour = "#30343b") +
    scale_fill_identity() + scale_y_reverse() +
    scale_x_continuous(limits = c(0, 1), breaks = c(.32, .68), labels = c(payload$fromLabel, payload$toLabel), position = "top") +
    labs(title = payload$title, subtitle = wrap_chart_text(payload$subtitle, 85), x = NULL, y = NULL,
         caption = paste0("带宽为", payload$unit, "。")) +
    chart_theme() + theme(panel.grid = element_blank(), axis.ticks = element_blank(), axis.text.y = element_blank())
}

case_sankey_widget <- function(payload, common) {
  links <- case_sankey_data(payload)
  nodes <- function(labels, stage, prefix) {
    names <- names(sort(tapply(links$count, labels, sum), decreasing = TRUE))
    lapply(seq_along(names), function(i) list(name = paste0(prefix, names[[i]]), labelText = names[[i]], depth = stage,
      itemStyle = list(color = CASE_FLOW_COLORS[[i]]), label = list(position = if (stage == 0L) "left" else "right")))
  }
  flow <- lapply(seq_len(nrow(links)), function(i) list(source = paste0("from:", links$from[[i]]), target = paste0("to:", links$to[[i]]),
    value = links$count[[i]], displayLabel = paste(links$from[[i]], links$to[[i]], sep = " → "),
    unit = payload$unit, proportion = round(100 * links$count[[i]] / payload$total, 1)))
  common$tooltip$formatter <- htmlwidgets::JS("function(p){if(p.dataType==='edge'){return p.data.displayLabel+'\\n'+p.data.unit+' '+p.value+'（占图中总量 '+p.data.proportion+'%）';}return p.data.labelText+'\\n计数 '+p.value;}")
  echarts4r::e_list(echarts4r::e_charts(renderer = "svg", height = "490px"), c(common, list(
    series = list(list(type = "sankey", left = "25%", right = "25%", top = 30, bottom = 25, nodeWidth = 14, nodeGap = 14,
      nodeAlign = "justify", draggable = FALSE, emphasis = list(focus = "adjacency"),
      label = list(formatter = htmlwidgets::JS("function(p){return p.data.labelText;}"), width = 130, overflow = "truncate", color = "#263646"),
      lineStyle = list(color = "source", opacity = .38, curveness = .49),
      data = c(nodes(links$from, 0L, "from:"), nodes(links$to, 1L, "to:")), links = flow))
  )))
}

case_rule_network_data <- function(payload) {
  rows <- case_rule_data(payload)
  rows$antecedent <- vapply(payload$data, function(row) case_label(row$antecedent), character(1))
  rows$consequent <- vapply(payload$data, function(row) case_label(row$consequent), character(1))
  position <- function(labels) {
    y <- if (length(labels) > 1L) seq(.08, .92, length.out = length(labels)) else .5
    setNames(y, labels)
  }
  right <- position(names(sort(tapply(rows$count, rows$consequent, sum), decreasing = TRUE)))
  rows$right <- unname(right[rows$consequent])
  incident <- split(seq_len(nrow(rows)), rows$antecedent)
  centres <- vapply(incident, function(i) weighted.mean(rows$right[i], rows$count[i]), numeric(1))
  rows$left <- unname(position(names(sort(centres)))[rows$antecedent])
  rows$width <- 0.8 + 3 * sqrt(rows$count / max(rows$count))
  palette <- grDevices::colorRampPalette(c("#79678d", "#317a8b", "#194965"))(16L)
  span <- diff(range(rows$lift))
  rows$colour <- palette[if (span == 0) rep(12L, nrow(rows)) else 1L + floor(15 * (rows$lift - min(rows$lift)) / span)]
  rows
}

make_case_rule_network_plot <- function(payload) {
  rows <- case_rule_network_data(payload)
  left <- unique(data.frame(x = .23, y = rows$left, label = rows$antecedent, kind = "前项"))
  right <- unique(data.frame(x = .77, y = rows$right, label = rows$consequent, kind = "后项"))
  ggplot() +
    geom_segment(data = rows, aes(x = .245, xend = .755, y = left, yend = right, linewidth = width, colour = colour),
                 alpha = .55, arrow = grid::arrow(length = grid::unit(1.8, "mm"), type = "closed")) +
    geom_text(data = rbind(left, right), aes(x, y, label = label, hjust = ifelse(kind == "前项", 1, 0)),
              size = 3.1, family = PLOT_FONT_FAMILY, colour = "#263646") +
    scale_linewidth_identity() + scale_colour_identity() + scale_y_reverse(limits = c(1, 0)) +
    scale_x_continuous(limits = c(0, 1), breaks = c(.23, .77), labels = c("规则前项", "规则后项"), position = "top") +
    labs(title = payload$title, subtitle = wrap_chart_text(payload$subtitle, 86), x = NULL, y = NULL,
         caption = "边宽随共现诊次数增大而加粗。边色由紫至深蓝表示提升度由低到高。") +
    chart_theme() + theme(panel.grid = element_blank(), axis.ticks = element_blank(), axis.text.y = element_blank())
}

case_rule_network_widget <- function(payload, common) {
  rows <- case_rule_network_data(payload)
  nodes <- function(labels, y, side, prefix, colour) {
    i <- which(!duplicated(labels))
    lapply(i, function(j) list(id = paste0(prefix, labels[[j]]), name = labels[[j]], x = if (side == "left") 0 else 800,
      y = 530 * y[[j]], itemStyle = list(color = colour),
      label = list(position = side, distance = 7, width = 124, overflow = "truncate")))
  }
  links <- lapply(seq_len(nrow(rows)), function(i) list(source = paste0("a:", rows$antecedent[[i]]),
    target = paste0("c:", rows$consequent[[i]]), displayLabel = rows$label[[i]],
    support = rows$support[[i]], confidence = rows$confidence[[i]], lift = rows$lift[[i]], count = rows$count[[i]],
    lineStyle = list(width = rows$width[[i]], color = rows$colour[[i]], opacity = .46)))
  common$tooltip$formatter <- htmlwidgets::JS("function(p){var d=p.data;if(p.dataType!=='edge')return d.name;return d.displayLabel+'\\n共现 '+d.count+' 诊次\\n支持度 '+d.support.toFixed(2)+'% · 置信度 '+d.confidence.toFixed(2)+'%\\n提升度 '+d.lift.toFixed(3);}")
  echarts4r::e_list(echarts4r::e_charts(renderer = "svg", height = "565px"), c(common, list(
    series = list(list(type = "graph", layout = "none", left = "27%", right = "27%", top = 37, bottom = 22,
      symbol = "roundRect", symbolSize = c(9, 9), nodeScaleRatio = .1,
      label = list(show = TRUE, fontSize = 13, color = "#263646"), labelLayout = list(hideOverlap = TRUE),
      edgeSymbol = c("none", "arrow"), edgeSymbolSize = c(0, 9), emphasis = list(focus = "adjacency", lineStyle = list(opacity = .92)),
      data = c(nodes(rows$antecedent, rows$left, "left", "a:", "#286274"), nodes(rows$consequent, rows$right, "right", "c:", "#9c633e")),
      links = links)),
    media = list(list(query = list(maxWidth = 470), option = list(series = list(list(
      symbolSize = c(7, 4), edgeSymbolSize = c(0, 5), label = list(fontSize = 11))))))
  )))
}

case_rule_matrix_data <- function(payload) {
  rows <- case_rule_data(payload)
  if (nrow(rows) > 18L || anyDuplicated(rows$label)) stop("invalid rule matrix dimensions", call. = FALSE)
  labels <- c("支持度", "置信度", "提升度")
  lift_max <- max(1, rows$lift)
  data.frame(rule = factor(rep(rows$label, 3L), levels = rev(rows$label)),
             metric = factor(rep(labels, each = nrow(rows)), levels = labels),
             text = c(sprintf("%.2f%%", rows$support), sprintf("%.2f%%", rows$confidence), sprintf("%.3f", rows$lift)),
             intensity = c(rows$support / 100, rows$confidence / 100, rows$lift / lift_max))
}

make_case_rule_matrix_plot <- function(payload) {
  cells <- case_rule_matrix_data(payload)
  cells$ink <- ifelse(cells$intensity >= .49, "white", "#263646")
  ggplot(cells, aes(metric, rule, fill = intensity)) +
    geom_tile(colour = "white", linewidth = .8) +
    geom_text(aes(label = text, colour = ink), size = 3.55, family = PLOT_FONT_FAMILY) + scale_colour_identity() +
    scale_fill_gradientn(colours = CASE_HEAT_COLORS, limits = c(0, 1), guide = "none") +
    scale_x_discrete(position = "top") + scale_y_discrete(labels = function(x) wrap_chart_text(x, 26)) +
    labs(title = payload$title, subtitle = wrap_chart_text(payload$subtitle, 85), x = NULL, y = NULL,
         caption = "颜色按列标定：支持度和置信度为 0–100%，提升度为 0 至图中最大提升度。") +
    chart_theme() + theme(panel.grid = element_blank(), axis.ticks = element_blank())
}

case_rule_matrix_widget <- function(payload, common) {
  cells <- case_rule_matrix_data(payload)
  colours <- grDevices::colorRampPalette(CASE_HEAT_COLORS)(101L)
  data <- lapply(seq_len(nrow(cells)), function(i) {
    score <- cells$intensity[[i]]
    list(name = as.character(cells$rule[[i]]), text = cells$text[[i]], metric = as.character(cells$metric[[i]]),
         value = c(as.integer(cells$metric[[i]]) - 1L, as.integer(cells$rule[[i]]) - 1L, score),
         itemStyle = list(color = colours[[1L + round(100 * score)]], borderColor = "white", borderWidth = 1.4),
         label = list(color = if (score < .49) "#263646" else "white"))
  })
  common$tooltip$formatter <- htmlwidgets::JS("function(p){return p.name+'\\n'+p.data.metric+'：'+p.data.text;}")
  echarts4r::e_list(echarts4r::e_charts(renderer = "svg", height = "555px"), c(common, list(
    grid = list(left = "38%", right = 16, bottom = 16, top = 49),
    xAxis = list(type = "category", position = "top", data = as.list(levels(cells$metric)), axisTick = list(show = FALSE)),
    yAxis = list(type = "category", data = as.list(levels(cells$rule)), axisTick = list(show = FALSE),
                 axisLabel = list(width = 190, overflow = "truncate", interval = 0)),
    visualMap = list(show = FALSE, dimension = 2L, min = 0, max = 1, inRange = list(color = CASE_HEAT_COLORS)),
    series = list(list(type = "heatmap", label = list(show = TRUE, formatter = htmlwidgets::JS("function(p){return p.data.text;}")), data = data))
  )))
}

case_similarity_grid <- function(payload) {
  fit <- case_cluster_fit(payload)
  order <- fit$tree$order
  labels <- fit$labels[order]
  similarity <- round(100 * (1 - as.matrix(fit$distance)[order, order]), 1)
  coordinates <- expand.grid(x = seq_along(labels), y = seq_along(labels))
  c(payload, list(view3D = TRUE, xLabels = as.list(labels), yLabels = as.list(labels), xLabel = "中药", yLabel = "中药",
    valueLabel = "Jaccard 相似度（%）", valueMax = 100, data = lapply(seq_len(nrow(coordinates)), function(i) {
      x <- coordinates$x[[i]]
      y <- coordinates$y[[i]]
      list(x = labels[[x]], y = labels[[y]], value = similarity[x, y])
    })))
}

case_rule_axes <- function(rows) {
  list(x = c(0, min(100, ceiling((max(rows$support) + 2) / 5) * 5)),
       y = c(max(0, floor((min(rows$confidence) - 3) / 5) * 5),
             min(100, ceiling((max(rows$confidence) + 3) / 5) * 5)))
}

make_case_rule_plot <- function(payload) {
  rows <- case_rule_data(payload)
  limits <- case_rule_axes(rows)
  ggplot(rows, aes(support, confidence)) +
    geom_point(aes(size = count, fill = lift), shape = 21, colour = "white", stroke = 0.45, alpha = 0.87) +
    geom_text_repel(data = head(rows, 5L), aes(label = label), seed = 87, max.overlaps = 5, size = 3, family = PLOT_FONT_FAMILY) +
    scale_size_area(max_size = 11, name = "共现诊次数") +
    scale_fill_gradient2(low = "#A85730", mid = "#C9CEDB", high = "#254F85", midpoint = 1, name = "提升度") +
    guides(size = guide_legend(override.aes = list(fill = "#5379A1"))) +
    scale_x_continuous(limits = limits$x) + scale_y_continuous(limits = limits$y) +
    labs(title = payload$title, subtitle = wrap_chart_text(payload$subtitle %||% "", width = 92), x = "支持度（%）", y = "置信度（%）") +
    chart_theme()
}

CASE_CLUSTER_PALETTE <- c("#23679A", "#AB5134", "#21816E", "#865B98", "#8E6B2D", "#C64869", "#535F75", "#80623E")

case_mds_data <- function(payload) {
  fit <- case_cluster_fit(payload)
  if (length(fit$labels) < 4L || sum(fit$distance > 0) == 0) stop("too few distinct herb profiles", call. = FALSE)
  projection <- suppressWarnings(stats::cmdscale(fit$distance, k = 3, eig = TRUE, add = TRUE))
  points <- projection$points
  coordinates <- cbind(points, matrix(0, nrow(points), 3L - ncol(points)))
  rows <- data.frame(label = fit$labels, m1 = coordinates[, 1L], m2 = coordinates[, 2L], m3 = coordinates[, 3L],
                     group = factor(fit$groups))
  attr(rows, "projectionFit") <- projection$GOF[[2L]]
  attr(rows, "dimensions") <- ncol(points)
  rows
}

make_case_mds_plot <- function(payload) {
  rows <- case_mds_data(payload)
  pairs <- rbind(
    transform(rows, x = m1, y = m2, plane = "轴 1 × 轴 2"),
    transform(rows, x = m1, y = m3, plane = "轴 1 × 轴 3"),
    transform(rows, x = m2, y = m3, plane = "轴 2 × 轴 3")
  )
  ggplot(pairs, aes(x, y, colour = group)) +
    geom_point(size = 3) +
    geom_text_repel(aes(label = label), seed = 21, size = 2.8, max.overlaps = 8, family = PLOT_FONT_FAMILY) +
    facet_wrap(~plane, nrow = 1) + coord_equal() +
    scale_colour_manual(values = CASE_CLUSTER_PALETTE, name = "层次聚类组") +
    labs(title = payload$title, subtitle = wrap_chart_text(payload$subtitle %||% "", width = 92), x = "主坐标", y = "主坐标",
         caption = sprintf("经典多维尺度分析（Cailliez 校正） · 有效轴 %d · 正特征值拟合度 %.1f%%",
                           attr(rows, "dimensions"), 100 * attr(rows, "projectionFit"))) +
    chart_theme() + theme(legend.position = "bottom")
}

case_exploration_html <- function(payload) {
  common <- list(backgroundColor = "#ffffff", animation = FALSE,
                 textStyle = list(fontFamily = BROWSER_FONT_FAMILY),
                 tooltip = list(trigger = "item", renderMode = "richText", confine = TRUE))
  widget <- if (payload$chartType == "case_sankey") {
    case_sankey_widget(payload, common)
  } else if (payload$chartType == "case_rule_network") {
    case_rule_network_widget(payload, common)
  } else if (payload$chartType == "case_rule_matrix") {
    case_rule_matrix_widget(payload, common)
  } else if (payload$chartType %in% c("case_heatmap", "case_similarity")) {
    case_heatmap_widget(if (payload$chartType == "case_similarity") case_similarity_grid(payload) else payload, common)
  } else if (payload$chartType == "case_mds3d") {
    data <- case_mds_data(payload)
    chart <- echarts4r::e_scatter_3d(echarts4r::e_charts(data, m1, renderer = "canvas", height = "660px"),
                                    m2, m3, bind = label)
    series <- lapply(levels(data$group), function(group) {
      group_rows <- data[data$group == group, ]
      list(name = paste("聚类组", group), type = "scatter3D", symbolSize = 10,
           itemStyle = list(color = CASE_CLUSTER_PALETTE[[as.integer(group)]]),
           data = lapply(seq_len(nrow(group_rows)), function(i) list(name = group_rows$label[[i]],
             value = unname(as.numeric(group_rows[i, c("m1", "m2", "m3")])))))
    })
    echarts4r::e_list(chart, c(common, list(
      xAxis3D = list(type = "value", name = "轴 1", splitNumber = 4), yAxis3D = list(type = "value", name = "轴 2", splitNumber = 4),
      zAxis3D = list(type = "value", name = "轴 3", splitNumber = 4), legend = list(top = 8),
      grid3D = list(boxWidth = 110, boxHeight = 105, boxDepth = 110,
                    viewControl = list(distance = 225, alpha = 22, beta = 25, autoRotate = FALSE)),
      series = series
    )))
  } else {
    rows <- case_rule_data(payload)
    limits <- case_rule_axes(rows)
    common$tooltip$formatter <- htmlwidgets::JS("function(p){var v=p.value;return p.name+'\\n支持度 '+v[0].toFixed(2)+'%\\n置信度 '+v[1].toFixed(2)+'%\\n共现 '+v[2]+' 诊次\\n提升度 '+v[3].toFixed(3);}")
    echarts4r::e_list(echarts4r::e_charts(renderer = "svg", height = "600px"), c(common, list(
      grid = list(left = 85, right = 65, bottom = 72, top = 40),
      xAxis = list(type = "value", min = limits$x[[1L]], max = limits$x[[2L]], name = "支持度（%）", nameLocation = "middle", nameGap = 35),
      yAxis = list(type = "value", min = limits$y[[1L]], max = limits$y[[2L]], name = "置信度（%）", nameLocation = "middle", nameGap = 46),
      visualMap = list(min = min(rows$lift), max = max(max(rows$lift), min(rows$lift) + .001), dimension = 3L,
                       orient = "horizontal", left = "center", bottom = 3, text = c("提升度", ""),
                       inRange = list(color = c("#C4BDD5", "#254F85"))),
      series = list(list(type = "scatter", symbolSize = htmlwidgets::JS("function(v){return Math.min(32,5+Math.sqrt(v[2])*2);}"),
        data = lapply(seq_len(nrow(rows)), function(i) list(name = rows$label[[i]],
          value = c(rows$support[[i]], rows$confidence[[i]], rows$count[[i]], rows$lift[[i]])))))
    )))
  }
  rendered <- escape_widget_json(htmltools::renderTags(widget))
  quality <- if (payload$chartType == "case_mds3d") {
    data <- case_mds_data(payload)
    sprintf("拖动旋转，滚轮缩放。有效轴 %d，正特征值拟合度 %.1f%%。空间距离是共现相似性的近似。",
            attr(data, "dimensions"), 100 * attr(data, "projectionFit"))
  } else if (isTRUE(payload$view3D) || payload$chartType == "case_similarity") {
    "拖动旋转，滚轮缩放。柱高和颜色表示同一指标，零值留空。也可切换静态平面图核对数值。"
  } else switch(payload$chartType,
    case_sankey = if (payload$unit == "病例组数") "流带宽度表示病例组数。两端各保留最常见的七种组合，其余归入其他。"
      else "每条流带表示一对证候与中药的同诊共现次数。一条诊次可贡献多对关系。",
    case_rule_network = "边宽表示共现诊次数，边色由紫至深蓝表示提升度由低到高。悬停连线查看完整指标。",
    case_rule_matrix = "颜色按列标定：支持度和置信度为 0–100%，提升度为 0 至图中最大提升度。",
    "悬停查看具体数值。")
  stages <- switch(payload$chartType,
    case_sankey = c(case_label(payload$fromLabel), case_label(payload$toLabel)),
    case_rule_network = c("规则前项", "规则后项"), NULL)
  stage_html <- if (length(stages)) paste0('<div class="stages"><strong>', escape_html(stages[[1L]]),
    '</strong><span aria-hidden="true">→</span><strong>', escape_html(stages[[2L]]), '</strong></div>') else ""
  display_subtitle <- sub(" · sha256-[[:xdigit:]]+-", " · ", payload$subtitle %||% "")
  paste0('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">',
         '<meta http-equiv="Content-Security-Policy" content="default-src &#39;none&#39;; script-src &#39;unsafe-inline&#39; &#39;unsafe-eval&#39;; style-src &#39;unsafe-inline&#39;; img-src data: blob:; connect-src &#39;none&#39;; base-uri &#39;none&#39;; form-action &#39;none&#39;">',
         '<style>body{font:15px/1.55 ', BROWSER_FONT_FAMILY, ';color:#263646;margin:0;padding:clamp(10px,2vw,20px)}h1{font-size:clamp(17px,3vw,22px);line-height:1.3;margin:0 0 8px}p{color:#536473;margin:6px 0;overflow-wrap:anywhere}.stages{display:flex;justify-content:space-between;gap:8px;padding:9px 21%;background:#f0f5f6;margin-top:14px;border-radius:6px}.stages span{color:#637984}@media(max-width:470px){.stages{padding-inline:9%}}</style>',
         '<title>', escape_html(payload$title), '</title>', inline_widget_dependencies(rendered$dependencies),
         '</head><body><h1>', escape_html(payload$title), '</h1><p>', escape_html(display_subtitle),
         '</p><p>', escape_html(quality), '</p>', stage_html, rendered$html, '</body></html>')
}
