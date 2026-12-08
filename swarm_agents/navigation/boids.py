import math

def normalize_vector(vector):
    magnitude = math.sqrt(
        sum(component ** 2 for component in vector)
    )
    if magnitude == 0:
        return (0.0, 0.0, 0.0)
    return tuple(component / magnitude for component in vector)

def calculate_distance(position_a, position_b):
    dx = position_a[0] - position_b[0]
    dz = position_a[2] - position_b[2]
    return math.sqrt(dx ** 2 + dz ** 2)

def calculate_separation(drone, neighbors, separation_radius):
    separation = [0.0, 0.0]
    for neighbor in neighbors:
        distance = calculate_distance(drone.position,neighbor.position)
        if 0 < distance < separation_radius:
            dx = drone.position[0] - neighbor.position[0]
            dz = drone.position[2] - neighbor.position[2]
            separation[0] += dx / distance
            separation[1] += dz / distance
    return normalize_vector(( separation[0],0.0, separation[1]))

def calculate_alignment(neighbors):
    if not neighbors:
        return (0.0, 0.0, 0.0)
    average_velocity = (
        sum(drone.velocity[0] for drone in neighbors) / len(neighbors),0.0,
        sum(drone.velocity[2] for drone in neighbors) / len(neighbors)
    )
    return normalize_vector(average_velocity)

def calculate_cohesion(drone, neighbors):
    if not neighbors:
        return (0.0, 0.0, 0.0)
    center_x = sum(
        neighbor.position[0] for neighbor in neighbors) / len(neighbors)
    center_z = sum(
        neighbor.position[2] for neighbor in neighbors) / len(neighbors)
    direction = (
        center_x - drone.position[0],0.0, center_z - drone.position[2]
    )
    return normalize_vector(direction)

def calculate_boids_velocity(
    drone,
    drones,
    separation_radius,
    neighbor_radius,
    separation_weight,
    alignment_weight,
    cohesion_weight
):
    neighbors = [
        other for other in drones
        if other is not drone and calculate_distance(
            drone.position,
            other.position
        ) <= neighbor_radius
    ]
    if not neighbors:
        return (0.0, 0.0, 0.0)

    separation = calculate_separation(drone, neighbors, separation_radius)
    alignment = calculate_alignment(neighbors)
    cohesion = calculate_cohesion(drone, neighbors)
    desired_velocity = (
        separation[0] * separation_weight+ alignment[0] * alignment_weight+ cohesion[0] * cohesion_weight,0.0,
        separation[2] * separation_weight+ alignment[2] * alignment_weight+ cohesion[2] * cohesion_weight
    )
    direction = normalize_vector(desired_velocity)
    return tuple(component * drone.max_speed for component in direction
    )
