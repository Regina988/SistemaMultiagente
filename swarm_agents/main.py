
from model import DroneModel


parameters = {
    "initial_positions": [
        (0.0, 30.0, 0.0),
        (-25.0, 30.0, 0.0),
        (25.0, 30.0, 0.0),
        (0.0, 30.0, 35.0)
    ],
    "step_duration_s": 1.0,
    "max_speed": 10.0
}

model = DroneModel(parameters)

model.run(steps=50, display=False)

print("Posiciones finales:")

for drone in model.drones:
    print(drone.drone_id, drone.position)

print("Posiciones finales:")

for drone in model.drones:
    print(
        drone.drone_id,
        "Position:", drone.position,
        "Target:", drone.target
    )
print("\nEstado de navegación:")

for drone in model.drones:

    dx = drone.target[0] - drone.position[0]
    dz = drone.target[2] - drone.position[2]

    distance = (dx ** 2 + dz ** 2) ** 0.5

    print(
        drone.drone_id,
        "Distance to target:", round(distance, 2),
        "Velocity:", drone.velocity
    )
