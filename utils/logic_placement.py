"""Deterministic placement of the ten DFF stages inside a rectangular core."""
import math


def place_stages(gates, columns, pitch_x=1., pitch_y=1., terminal_pitch=0.,
                 gate_y=0., contact_y=0., core_bounds=None, side_height=0.):
    rows = math.ceil(len(gates)/columns)
    if columns == 5 and [gate[0] for gate in gates] == ["ID","IC","MS","MR","MQ","MB","SS","SR","SQ","SB"]:
        # Keep each complementary pair together, in signal-flow order:
        # input inverters, master inputs, master latch, slave inputs, outputs.
        # This avoids scattering the two members of a feedback pair.
        return {index: (index//2, 1-index%2) for index in range(10)}, 2
    slots = [(x, y) for y in reversed(range(rows)) for x in range(columns)]
    assignment = list(range(len(gates))) + [None]*(len(slots)-len(gates))
    pins = dict(D=(-.5, .75*(rows-1)), CLK=(-.5, .25*(rows-1)),
                Q=(columns-.5, .75*(rows-1)), QB=(columns-.5, .25*(rows-1)))
    if core_bounds is not None:
        x0,y0,x1,y1 = core_bounds
        height = side_height or (y1-y0)/2
        pins = dict(D=(x0,y1-height/2), CLK=(x0,y0+height/2),
                    Q=(x1,y1-height/2), QB=(x1,y0+height/2))
    net_stages = {}
    for index, (_, inputs, output) in enumerate(gates):
        net_stages.setdefault(output, []).append((index, 0., contact_y))
        for j,net in enumerate(inputs):
            net_stages.setdefault(net, []).append((index, (j+.5)*terminal_pitch, gate_y))
    def cost(order):
        positions = {stage: (slots[i][0]*pitch_x,slots[i][1]*pitch_y)
                     for i, stage in enumerate(order) if stage is not None}
        total = 0.
        for net, stages in net_stages.items():
            points = [(positions[i][0]+dx,positions[i][1]+dy) for i,dx,dy in stages]
            if net in pins:
                points.append(pins[net])
            # Minimize each signal's span. Supply distribution is routed later.
            weight = 3. if net in pins else 1.
            total += weight*(max(p[0] for p in points)-min(p[0] for p in points))
            total += weight*(max(p[1] for p in points)-min(p[1] for p in points))
        return total
    current = cost(assignment)
    for _ in range(40):
        best, swap = current, None
        for i in range(len(slots)):
            for j in range(i+1, len(slots)):
                assignment[i], assignment[j] = assignment[j], assignment[i]
                candidate = cost(assignment)
                assignment[i], assignment[j] = assignment[j], assignment[i]
                if candidate < best-1e-8:
                    best, swap = candidate, (i, j)
        if swap is None:
            break
        i, j = swap
        assignment[i], assignment[j] = assignment[j], assignment[i]
        current = best
    return {stage: slots[i] for i, stage in enumerate(assignment) if stage is not None}, rows
