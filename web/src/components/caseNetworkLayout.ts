export type LayoutNode = { id: string; type: string; label: string };
export type LayoutEdge = {
  id: string;
  source: string;
  target: string;
  type: string;
  label: string;
  explicit: boolean;
  weight?: number;
};
export type Point = { x: number; y: number };
export type RoutedEdge = LayoutEdge & {
  start: Point;
  end: Point;
  control1: Point;
  control2: Point;
  points: Point[];
  angle: number;
};
export type NetworkLayout = {
  points: Map<string, Point>;
  width: number;
  height: number;
  crossings: number;
  edgeNodeCollisions: number;
  nodeOverlaps: number;
};

const NODE_RADIUS = 28;
const COLUMN_WIDTH = 230;
const ROW_HEIGHT = 106;
const MIN_WIDTH = 1200;
const MIN_HEIGHT = 700;
const MARGIN_X = 105;
const MARGIN_Y = 85;

const typeTieRank = new Map([
  ["western_diagnosis", 0],
  ["tcm_diagnosis", 1],
  ["syndrome", 2],
  ["treatment", 3],
  ["prescription", 4],
  ["formula", 5],
  ["herb", 6],
  ["tongue", 7],
  ["pulse", 8],
  ["symptom", 9],
]);

function stronglyConnectedComponents(nodes: LayoutNode[], edges: LayoutEdge[]) {
  const ids = nodes.map(node => node.id);
  const adjacency = new Map(ids.map(id => [id, new Set<string>()]));
  for (const edge of edges) {
    if (edge.source !== edge.target && adjacency.has(edge.source) && adjacency.has(edge.target)) {
      adjacency.get(edge.source)!.add(edge.target);
    }
  }
  let nextIndex = 0;
  const indices = new Map<string, number>();
  const lowLinks = new Map<string, number>();
  const stack: string[] = [];
  const onStack = new Set<string>();
  const components: string[][] = [];

  function connect(id: string) {
    indices.set(id, nextIndex);
    lowLinks.set(id, nextIndex);
    nextIndex += 1;
    stack.push(id);
    onStack.add(id);

    for (const neighbor of adjacency.get(id) ?? []) {
      if (!indices.has(neighbor)) {
        connect(neighbor);
        lowLinks.set(id, Math.min(lowLinks.get(id)!, lowLinks.get(neighbor)!));
      } else if (onStack.has(neighbor)) {
        lowLinks.set(id, Math.min(lowLinks.get(id)!, indices.get(neighbor)!));
      }
    }

    if (lowLinks.get(id) !== indices.get(id)) return;
    const component: string[] = [];
    while (stack.length) {
      const member = stack.pop()!;
      onStack.delete(member);
      component.push(member);
      if (member === id) break;
    }
    components.push(component);
  }

  ids.forEach(id => {
    if (!indices.has(id)) connect(id);
  });
  return components;
}

function assignLayers(nodes: LayoutNode[], edges: LayoutEdge[]) {
  const components = stronglyConnectedComponents(nodes, edges);
  const componentOf = new Map<string, number>();
  components.forEach((component, index) => component.forEach(id => componentOf.set(id, index)));
  const componentEdges = components.map(() => new Set<number>());
  const indegree = components.map(() => 0);
  for (const edge of edges) {
    const source = componentOf.get(edge.source);
    const target = componentOf.get(edge.target);
    if (source === undefined || target === undefined || source === target || componentEdges[source].has(target)) continue;
    componentEdges[source].add(target);
    indegree[target] += 1;
  }
  const queue = indegree.flatMap((value, index) => value === 0 ? [index] : []);
  const levels = components.map(() => 0);
  while (queue.length) {
    const current = queue.shift()!;
    for (const target of componentEdges[current]) {
      levels[target] = Math.max(levels[target], levels[current] + 1);
      indegree[target] -= 1;
      if (indegree[target] === 0) queue.push(target);
    }
  }

  const nodeById = new Map(nodes.map(node => [node.id, node]));
  const degree = new Map(nodes.map(node => [node.id, 0]));
  for (const edge of edges) {
    degree.set(edge.source, (degree.get(edge.source) ?? 0) + 1);
    degree.set(edge.target, (degree.get(edge.target) ?? 0) + 1);
  }
  const layers = new Map<number, string[]>();
  for (const [id, component] of componentOf) {
    const level = levels[component];
    if (!layers.has(level)) layers.set(level, []);
    layers.get(level)!.push(id);
  }
  return [...layers].sort((left, right) => left[0] - right[0]).map(([, ids]) => ids.sort((left, right) => {
    const leftNode = nodeById.get(left);
    const rightNode = nodeById.get(right);
    return (degree.get(right) ?? 0) - (degree.get(left) ?? 0)
      || (typeTieRank.get(leftNode?.type ?? "") ?? 99) - (typeTieRank.get(rightNode?.type ?? "") ?? 99)
      || (leftNode?.label ?? left).localeCompare(rightNode?.label ?? right, "zh-CN");
  }));
}

function reduceLayerCrossings(layers: string[][], edges: LayoutEdge[]) {
  const neighbors = new Map<string, Set<string>>();
  for (const layer of layers) layer.forEach(id => neighbors.set(id, new Set()));
  for (const edge of edges) {
    neighbors.get(edge.source)?.add(edge.target);
    neighbors.get(edge.target)?.add(edge.source);
  }
  const order = new Map<string, number>();
  layers.forEach(layer => layer.forEach((id, index) => order.set(id, index)));

  for (let pass = 0; pass < 10; pass += 1) {
    const sequence = pass % 2 === 0
      ? layers.map((_, index) => index).slice(1)
      : layers.map((_, index) => layers.length - 1 - index).slice(0, Math.max(0, layers.length - 1));
    for (const layerIndex of sequence) {
      layers[layerIndex].sort((left, right) => {
        const average = (id: string) => {
          const values = [...(neighbors.get(id) ?? [])]
            .filter(neighbor => order.get(neighbor) !== undefined)
            .map(neighbor => order.get(neighbor)!);
          return values.length ? values.reduce((sum, value) => sum + value, 0) / values.length : order.get(id) ?? 0;
        };
        return average(left) - average(right) || (order.get(left) ?? 0) - (order.get(right) ?? 0);
      });
      layers[layerIndex].forEach((id, index) => order.set(id, index));
    }
  }
  return layers;
}

function relationAwareOrdering(layers: string[][], nodes: LayoutNode[], edges: LayoutEdge[]) {
  const nodeById = new Map(nodes.map(node => [node.id, node]));
  const order = new Map<string, number>();
  const edgesByLayer = layers.map(() => [] as LayoutEdge[]);
  layers.forEach(layer => layer.forEach((id, position) => order.set(id, position)));
  const layerOf = new Map<string, number>();
  layers.forEach((layer, layerIndex) => layer.forEach(id => layerOf.set(id, layerIndex)));
  for (const edge of edges) {
    const sourceLayer = layerOf.get(edge.source);
    const targetLayer = layerOf.get(edge.target);
    if (sourceLayer === undefined || targetLayer === undefined) continue;
    const index = sourceLayer < targetLayer ? targetLayer : sourceLayer;
    edgesByLayer[index]?.push(edge);
  }

  for (let pass = 0; pass < 12; pass += 1) {
    const forward = pass % 2 === 0;
    const indices = forward
      ? layers.map((_, index) => index).slice(1)
      : layers.map((_, index) => layers.length - index - 1).slice(0, -1);
    for (const layerIndex of indices) {
      const adjacentLayer = forward ? layerIndex - 1 : layerIndex + 1;
      const linked = new Map<string, Array<{ id: string; rank: number; weight: number }>>();
      for (const edge of edgesByLayer[Math.max(layerIndex, adjacentLayer)] ?? []) {
        const current = forward ? edge.target : edge.source;
        const neighbor = forward ? edge.source : edge.target;
        if (layerOf.get(current) !== layerIndex || layerOf.get(neighbor) !== adjacentLayer) continue;
        if (!linked.has(current)) linked.set(current, []);
        linked.get(current)!.push({
          id: neighbor,
          rank: (typeTieRank.get(nodeById.get(neighbor)?.type ?? "") ?? 99) * 100
            + (order.get(neighbor) ?? 0),
          weight: Math.max(1, edge.weight ?? 1),
        });
      }

      const priorOrder = new Map(layers[layerIndex].map((id, index) => [id, index]));
      layers[layerIndex].sort((left, right) => {
        const barycenter = (id: string) => {
          const neighbors = linked.get(id) ?? [];
          const weight = neighbors.reduce((sum, item) => sum + item.weight, 0);
          return weight
            ? neighbors.reduce((sum, item) => sum + item.rank * item.weight, 0) / weight
            : (typeTieRank.get(nodeById.get(id)?.type ?? "") ?? 99) * 100
              + (priorOrder.get(id) ?? 0);
        };
        return barycenter(left) - barycenter(right)
          || (priorOrder.get(left) ?? 0) - (priorOrder.get(right) ?? 0);
      });
      layers[layerIndex].forEach((id, index) => order.set(id, index));
    }
  }
  return layers;
}

function positionsFor(layers: string[][]) {
  const maxRows = Math.max(1, ...layers.map(layer => layer.length));
  const width = Math.max(MIN_WIDTH, 2 * MARGIN_X + (layers.length - 1) * COLUMN_WIDTH);
  const height = Math.max(MIN_HEIGHT, 2 * MARGIN_Y + (maxRows - 1) * ROW_HEIGHT);
  const points = new Map<string, Point>();
  layers.forEach((layer, layerIndex) => {
    const span = (layer.length - 1) * ROW_HEIGHT;
    const startY = (height - span) / 2;
    layer.forEach((id, index) => {
      points.set(id, {
        x: MARGIN_X + layerIndex * COLUMN_WIDTH,
        y: startY + index * ROW_HEIGHT,
      });
    });
  });
  return { points, width, height };
}

function segmentIntersection(firstStart: Point, firstEnd: Point, secondStart: Point, secondEnd: Point) {
  if (
    firstStart.x === secondStart.x && firstStart.y === secondStart.y
    || firstStart.x === secondEnd.x && firstStart.y === secondEnd.y
    || firstEnd.x === secondStart.x && firstEnd.y === secondStart.y
    || firstEnd.x === secondEnd.x && firstEnd.y === secondEnd.y
  ) return false;
  const turn = (start: Point, end: Point, point: Point) =>
    (end.x - start.x) * (point.y - start.y) - (end.y - start.y) * (point.x - start.x);
  const firstA = turn(firstStart, firstEnd, secondStart);
  const firstB = turn(firstStart, firstEnd, secondEnd);
  const secondA = turn(secondStart, secondEnd, firstStart);
  const secondB = turn(secondStart, secondEnd, firstEnd);
  return firstA * firstB < 0 && secondA * secondB < 0;
}

function pointSegmentDistance(point: Point, start: Point, end: Point) {
  const dx = end.x - start.x;
  const dy = end.y - start.y;
  const lengthSquared = dx * dx + dy * dy;
  if (!lengthSquared) return Math.hypot(point.x - start.x, point.y - start.y);
  const t = Math.max(0, Math.min(1, ((point.x - start.x) * dx + (point.y - start.y) * dy) / lengthSquared));
  return Math.hypot(point.x - (start.x + t * dx), point.y - (start.y + t * dy));
}

function evaluateLayout(
  points: Map<string, Point>,
  nodes: LayoutNode[],
  edges: LayoutEdge[],
) {
  let crossings = 0;
  let edgeNodeCollisions = 0;
  let nodeOverlaps = 0;
  let totalLength = 0;
  const endpoints = edges.flatMap(edge => {
    const source = points.get(edge.source);
    const target = points.get(edge.target);
    return source && target ? [{ source, target, edge }] : [];
  });
  for (const item of endpoints) totalLength += Math.hypot(item.target.x - item.source.x, item.target.y - item.source.y);
  for (let first = 0; first < endpoints.length; first += 1) {
    for (let second = first + 1; second < endpoints.length; second += 1) {
      const left = endpoints[first];
      const right = endpoints[second];
      if (left.edge.source === right.edge.source || left.edge.source === right.edge.target
        || left.edge.target === right.edge.source || left.edge.target === right.edge.target) continue;
      if (segmentIntersection(left.source, left.target, right.source, right.target)) crossings += 1;
    }
  }
  for (const item of endpoints) {
    for (const node of nodes) {
      if (node.id === item.edge.source || node.id === item.edge.target) continue;
      const point = points.get(node.id);
      if (point && pointSegmentDistance(point, item.source, item.target) < NODE_RADIUS + 12) edgeNodeCollisions += 1;
    }
  }
  for (let first = 0; first < nodes.length; first += 1) {
    const left = points.get(nodes[first].id);
    for (let second = first + 1; second < nodes.length; second += 1) {
      const right = points.get(nodes[second].id);
      if (left && right && Math.hypot(left.x - right.x, left.y - right.y) < NODE_RADIUS * 2 + 20) nodeOverlaps += 1;
    }
  }
  return {
    crossings,
    edgeNodeCollisions,
    nodeOverlaps,
    score: nodeOverlaps * 1_000_000 + edgeNodeCollisions * 20_000 + crossings * 100_000 + totalLength,
  };
}

function optimizeLayerOrders(layers: string[][], nodes: LayoutNode[], edges: LayoutEdge[]) {
  let bestLayers = layers.map(layer => [...layer]);
  let bestPositions = positionsFor(bestLayers);
  let best = evaluateLayout(bestPositions.points, nodes, edges);

  for (let pass = 0; pass < 3; pass += 1) {
    for (const layer of bestLayers) {
      for (let index = 0; index < layer.length - 1; index += 1) {
        [layer[index], layer[index + 1]] = [layer[index + 1], layer[index]];
        const candidate = positionsFor(bestLayers);
        const evaluated = evaluateLayout(candidate.points, nodes, edges);
        if (evaluated.score + 1e-6 < best.score) {
          best = evaluated;
          bestPositions = candidate;
          bestLayers = bestLayers.map(item => [...item]);
        } else {
          [layer[index], layer[index + 1]] = [layer[index + 1], layer[index]];
        }
      }
    }
  }
  return { layers: bestLayers, ...bestPositions, ...best };
}

export function computeNetworkLayout(nodes: LayoutNode[], edges: LayoutEdge[]): NetworkLayout {
  if (!nodes.length) {
    return { points: new Map(), width: MIN_WIDTH, height: MIN_HEIGHT, crossings: 0, edgeNodeCollisions: 0, nodeOverlaps: 0 };
  }
  const layers = relationAwareOrdering(reduceLayerCrossings(assignLayers(nodes, edges), edges), nodes, edges);
  const optimized = optimizeLayerOrders(layers, nodes, edges);
  return {
    points: optimized.points,
    width: optimized.width,
    height: optimized.height,
    crossings: optimized.crossings,
    edgeNodeCollisions: optimized.edgeNodeCollisions,
    nodeOverlaps: optimized.nodeOverlaps,
  };
}

function endpoint(point: Point, toward: Point, radius: number) {
  const angle = Math.atan2(toward.y - point.y, toward.x - point.x);
  return { x: point.x + radius * Math.cos(angle), y: point.y + radius * Math.sin(angle) };
}

function sampleCubic(start: Point, control1: Point, control2: Point, end: Point, steps = 24) {
  return Array.from({ length: steps + 1 }, (_, index) => {
    const t = index / steps;
    const inverse = 1 - t;
    return {
      x: inverse ** 3 * start.x + 3 * inverse ** 2 * t * control1.x + 3 * inverse * t ** 2 * control2.x + t ** 3 * end.x,
      y: inverse ** 3 * start.y + 3 * inverse ** 2 * t * control1.y + 3 * inverse * t ** 2 * control2.y + t ** 3 * end.y,
    };
  });
}

function pathLength(points: Point[]) {
  return points.reduce((sum, point, index) => index
    ? sum + Math.hypot(point.x - points[index - 1].x, point.y - points[index - 1].y)
    : 0, 0);
}

function pathHitsNodes(points: Point[], edge: LayoutEdge, allNodes: LayoutNode[], positions: Map<string, Point>) {
  let hits = 0;
  for (const node of allNodes) {
    if (node.id === edge.source || node.id === edge.target) continue;
    const point = positions.get(node.id);
    if (!point) continue;
    if (points.some((pathPoint, index) => index > 0 && index < points.length - 1
      && pointSegmentDistance(point, points[index - 1], pathPoint) < NODE_RADIUS + 10)) hits += 1;
  }
  return hits;
}

function pathsCross(first: RoutedEdge, second: RoutedEdge) {
  if (first.source === second.source || first.source === second.target
    || first.target === second.source || first.target === second.target) return false;
  for (let firstIndex = 1; firstIndex < first.points.length; firstIndex += 1) {
    for (let secondIndex = 1; secondIndex < second.points.length; secondIndex += 1) {
      if (segmentIntersection(
        first.points[firstIndex - 1],
        first.points[firstIndex],
        second.points[secondIndex - 1],
        second.points[secondIndex],
      )) return true;
    }
  }
  return false;
}

export function routeNetworkEdges(
  edges: LayoutEdge[],
  nodes: LayoutNode[],
  positions: Map<string, Point>,
) {
  const pairGroups = new Map<string, LayoutEdge[]>();
  for (const edge of edges) {
    const key = JSON.stringify([edge.source, edge.target, edge.source === edge.target]);
    if (!pairGroups.has(key)) pairGroups.set(key, []);
    pairGroups.get(key)!.push(edge);
  }
  const routed: RoutedEdge[] = [];
  for (const edge of edges) {
    const sourcePoint = positions.get(edge.source);
    const targetPoint = positions.get(edge.target);
    if (!sourcePoint || !targetPoint) continue;
    const pair = pairGroups.get(JSON.stringify([edge.source, edge.target, edge.source === edge.target])) ?? [edge];
    const pairIndex = pair.findIndex(item => item.id === edge.id);
    const baseOffset = (pairIndex - (pair.length - 1) / 2) * 11;
    const dx = targetPoint.x - sourcePoint.x;
    const dy = targetPoint.y - sourcePoint.y;
    let best: RoutedEdge | null = null;
    let bestScore = Number.POSITIVE_INFINITY;

    for (const delta of [0, -1, 1, -2, 2, -3, 3]) {
      const offset = baseOffset + delta * 16;
      const start = endpoint(sourcePoint, targetPoint, NODE_RADIUS);
      const end = endpoint(targetPoint, sourcePoint, NODE_RADIUS);
      const control1 = Math.abs(dx) >= Math.abs(dy)
        ? { x: start.x + dx * .34, y: start.y + offset }
        : { x: start.x + offset, y: start.y + dy * .34 };
      const control2 = Math.abs(dx) >= Math.abs(dy)
        ? { x: end.x - dx * .34, y: end.y + offset }
        : { x: end.x + offset, y: end.y - dy * .34 };
      const points = sampleCubic(start, control1, control2, end);
      const nodeHits = pathHitsNodes(points, edge, nodes, positions);
      const crossings = routed.reduce((count, other) => count + Number(pathsCross({ ...edge, start, end, control1, control2, points, angle: 0 }, other)), 0);
      const candidate: RoutedEdge = {
        ...edge,
        start,
        end,
        control1,
        control2,
        points,
        angle: Math.atan2(end.y - points[points.length - 2].y, end.x - points[points.length - 2].x),
      };
      const routeCollisions = routed.reduce((count, other) => {
        const sameDirection = edge.source === other.source && edge.target === other.target;
        const reverseDirection = edge.source === other.target && edge.target === other.source;
        return count + Number(sameDirection || reverseDirection);
      }, 0);
      const score = nodeHits * 1_000_000 + crossings * 25_000
        + routeCollisions * 8_000 + pathLength(points);
      if (score < bestScore) {
        best = candidate;
        bestScore = score;
      }
    }
    if (best) routed.push(best);
  }
  let crossings = 0;
  for (let first = 0; first < routed.length; first += 1) {
    for (let second = first + 1; second < routed.length; second += 1) {
      if (pathsCross(routed[first], routed[second])) crossings += 1;
    }
  }
  const edgeNodeCollisions = routed.reduce((sum, edge) => sum + pathHitsNodes(edge.points, edge, nodes, positions), 0);
  return { edges: routed, crossings, edgeNodeCollisions };
}

type Box = { x: number; y: number; width: number; height: number };

function overlaps(first: Box, second: Box) {
  return Math.abs(first.x - second.x) < (first.width + second.width) / 2 + 5
    && Math.abs(first.y - second.y) < (first.height + second.height) / 2 + 5;
}

export function placeEdgeLabels(edges: RoutedEdge[], nodes: LayoutNode[], positions: Map<string, Point>, selected?: string) {
  const used: Box[] = nodes.flatMap(node => {
    const point = positions.get(node.id);
    return point ? [{ x: point.x, y: point.y, width: 168, height: 76 }] : [];
  });
  const prioritized = [...edges].sort((left, right) => Number(right.id === selected) - Number(left.id === selected));
  const labels = new Map<string, Point>();
  for (const edge of prioritized) {
    const width = Math.min(190, Math.max(48, [...edge.label].length * 14 + 18));
    let bestPoint: Point | undefined;
    let bestScore = Number.POSITIVE_INFINITY;
    for (const fraction of [.5, .42, .58, .34, .66, .26, .74, .18, .82]) {
      const index = Math.max(1, Math.min(edge.points.length - 2, Math.round(fraction * (edge.points.length - 1))));
      const point = edge.points[index];
      const box = { x: point.x, y: point.y, width, height: 24 };
      const collisions = used.reduce((count, item) => count + Number(overlaps(box, item)), 0);
      const score = collisions * 10_000 + Math.abs(fraction - .5) * 100;
      if (score < bestScore) {
        bestScore = score;
        bestPoint = point;
      }
    }
    if (!bestPoint) continue;
    const box = { x: bestPoint.x, y: bestPoint.y, width, height: 24 };
    used.push(box);
    labels.set(edge.id, bestPoint);
  }
  return labels;
}
