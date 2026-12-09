"""Dynamic exploration target selection for the drone swarm."""

import math
from swarm_agents.evaluation.coverage import (AREA_MIN_M,CELL_SIZE_M,CELLS_PER_AXIS,)

def world_to_cell(position):
    """Convert world X/Z coordinates into coverage-grid indices."""
    ix = int((position[0] - AREA_MIN_M) // CELL_SIZE_M)
    iz = int((position[2] - AREA_MIN_M) // CELL_SIZE_M)
    ix = max(0, min(ix, CELLS_PER_AXIS - 1))
    iz = max(0, min(iz, CELLS_PER_AXIS - 1))
    return iz, ix

def cell_to_world(iz, ix, altitude):
    """Convert a coverage-grid cell into its world-space center."""
    x = AREA_MIN_M + (ix + 0.5) * CELL_SIZE_M
    z = AREA_MIN_M + (iz + 0.5) * CELL_SIZE_M
    return (x, altitude, z)


def calculate_distance_xz(position_a, position_b):
    """Calculate horizontal distance between two positions."""
    dx = position_a[0] - position_b[0]
    dz = position_a[2] - position_b[2]
    return math.sqrt(dx ** 2 + dz ** 2)

def assign_exploration_targets(
    drones,
    coverage_grid,
    target_reached_m=8.0,
    coverage_weight=100.0,
    distance_weight=0.25
):
    """Assign different, persistent exploration targets to the drones."""
    grid = coverage_grid.cell_fractions
    reserved_cells = set()
    #Keep existing targets if they are still useful.
    for drone in drones:
        if drone.target is None:
            continue

        target_cell = world_to_cell(drone.target)

        target_coverage = grid[target_cell[0], target_cell[1]]

        distance = calculate_distance_xz(
            drone.position,
            drone.target
        )
        if target_coverage >= 1.0 or distance <= target_reached_m:
            drone.target = None
        else:
            reserved_cells.add(target_cell)

    # Assign new targets to drones that need one.
    for drone in drones:
        if drone.target is not None:
            continue
        best_cell = None
        best_score = float("inf")
        for iz in range(CELLS_PER_AXIS):
            for ix in range(CELLS_PER_AXIS):
                cell = (iz, ix)
                cell_coverage = float(grid[iz, ix])
                if cell_coverage >= 1.0:
                    continue
                if cell in reserved_cells:
                    continue
                candidate = cell_to_world(iz, ix,drone.position[1] )
                distance = calculate_distance_xz(drone.position, candidate )
                score = (cell_coverage * coverage_weight+ distance * distance_weight)
                if score < best_score:
                    best_score = score
                    best_cell = cell

        if best_cell is not None:
            drone.target = cell_to_world(best_cell[0],best_cell[1], drone.position[1])
            reserved_cells.add(best_cell)

def calculate_exploration_velocity(drone):
    """Calculate the velocity needed to move toward the assigned target."""
    if drone.target is None:
        return (0.0, 0.0, 0.0)
    dx = drone.target[0] - drone.position[0]
    dz = drone.target[2] - drone.position[2]
    distance = math.sqrt(dx ** 2 + dz ** 2)
    if distance == 0:
        return (0.0, 0.0, 0.0)
    return ((dx / distance) * drone.max_speed,0.0,(dz / distance) * drone.max_speed)