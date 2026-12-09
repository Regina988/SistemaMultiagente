"""AgentPy simulation and live camera-coverage evaluator."""

from __future__ import annotations

import math
from collections import deque

import agentpy as ap

from swarm_agents.navigation.boids import calculate_boids_velocity
from swarm_agents.agents.drone_agent import DroneAgent
from swarm_agents.navigation.movement import calculate_movement
from swarm_agents.evaluation.coverage import CoverageGrid, unpack_visibility_mask
from swarm_agents.evaluation.metrics import MetricsTracker
from swarm_agents.navigation.exploration import (assign_exploration_targets,calculate_exploration_velocity)
from swarm_agents.navigation.coordination import CoordinationManager


class DroneModel(ap.Model):
    """Controls drone movement and evaluates Unity camera observations."""

    def __init__(self, parameters=None):
        super().__init__(parameters)
        self._pending_observations = deque()
        self._live_started = False

    def setup(self):

        # Initialize drones
        initial_positions = self.p.get("initial_positions")

        if initial_positions is None or len(initial_positions) == 0:
            raise ValueError("At least one initial position must be provided")

        self.num_drones = len(initial_positions)

        initial_velocities = self.p.get("initial_velocities")

        if initial_velocities is None:
            initial_velocities = [
                (0.0, 0.0, 0.0)
                for _ in range(self.num_drones)
            ]

        if len(initial_velocities) != self.num_drones:
            raise ValueError(
                "Number of velocities must match number of drones"
            )

        max_speed = float(self.p.get("max_speed", 10.0))

        if not math.isfinite(max_speed) or max_speed <= 0:
            raise ValueError("max_speed must be a positive finite number")
        self.drones = ap.AgentList(self,self.num_drones,DroneAgent )
        self.drones_by_camera_id = {}

        for i, (drone, position, velocity) in enumerate(
            zip(self.drones, initial_positions, initial_velocities),
            start=1
        ):

            normalized_position = tuple(float(value) for value in position)
            normalized_velocity = tuple(float(value) for value in velocity)
            if len(normalized_position) != 3 or not all(
                math.isfinite(value) for value in normalized_position
            ):
                raise ValueError(
                    "Each initial position must have three finite coordinates"
                )

            if len(normalized_velocity) != 3 or not all(
                math.isfinite(value) for value in normalized_velocity
            ):
                raise ValueError(
                    "Each initial velocity must have three finite components"
                )

            drone.camera_id = i
            drone.drone_id = f"MAV_{i}"
            drone.position = normalized_position
            drone.velocity = normalized_velocity
            drone.max_speed = max_speed
            self.drones_by_camera_id[drone.camera_id] = drone
            
        # Initialize coordination manager
        self.coordination = CoordinationManager(
            self.drones,
            vote_ttl=self.p.get("vote_ttl", 3.0),
            timeout=self.p.get("coordination_timeout", 30.0),
            radius=self.p.get("candidate_radius", 4.0)
)

        # Initialize simulation timing
        self.step_duration_s = float(
            self.p.get("step_duration_s", 1.0)
        )

        if not math.isfinite(self.step_duration_s) or self.step_duration_s <= 0:
            raise ValueError(
                "step_duration_s must be a positive finite number"
            )

        # Initialize coverage and metrics
        self.coverage = CoverageGrid()
        self.metrics = MetricsTracker(self.step_duration_s)

        self.coverage_pct = 0.0
        self.distance_total_m = 0.0
        self.elapsed_sim_s = 0.0
        self.separation_radius = float(self.p.get("separation_radius", 10.0))
        self.neighbor_radius = float(self.p.get("neighbor_radius", 40.0))
        self.separation_weight = float(self.p.get("separation_weight", 1.5))
        self.alignment_weight = float(self.p.get("alignment_weight", 1.0))
        self.cohesion_weight = float(self.p.get("cohesion_weight", 1.0))
        self.boids_weight = float(self.p.get("boids_weight", 1.0))
        self.exploration_weight = float(self.p.get("exploration_weight", 1.5))
        if self.boids_weight < 0 or self.exploration_weight < 0:
            raise ValueError("Navigation weights cannot be negative")
        if self.boids_weight == 0 and self.exploration_weight == 0:
            raise ValueError("At least one navigation weight must be positive")
        if self.separation_radius <= 0:
            raise ValueError("separation_radius must be positive")
        if self.neighbor_radius < self.separation_radius:
            raise ValueError("neighbor_radius must be greater than or equal to separation_radius")
        if min(
            self.separation_weight,
            self.alignment_weight,
            self.cohesion_weight) < 0:
            raise ValueError("Boids weights cannot be negative")

    
    def step(self):
        self.coordination.expire()
        print("Después de expire:")
        for drone in self.drones:
            print(drone.drone_id, drone.position, drone.coordination_point)
        #Assign exploration targets only to dronesthat are not investigating a candidate.
        available_drones = [ drone for drone in self.drones if drone.coordination_point is None]
        assign_exploration_targets(available_drones,self.coverage)
        next_states = []
        # Calculate all drone velocities before moving any drone.
        for drone in self.drones:
            boids_velocity = calculate_boids_velocity(
                drone,
                self.drones,
                self.separation_radius,
                self.neighbor_radius,
                self.separation_weight,
                self.alignment_weight,
                self.cohesion_weight
            )
            if drone.coordination_point is not None:
                # Move toward the assigned candidate.
                dx = drone.coordination_point[0] - drone.position[0]
                dz = drone.coordination_point[1] - drone.position[2]
                distance = math.sqrt(dx ** 2 + dz ** 2)
                if distance > 0:
                    coordination_velocity = ( dx / distance * drone.max_speed,0.0,
                        dz / distance * drone.max_speed
                    )
                else:
                    coordination_velocity = (0.0, 0.0, 0.0)
                desired_velocity = (
                    boids_velocity[0] * self.boids_weight+ coordination_velocity[0] * 2.0,
                    0.0,
                    boids_velocity[2] * self.boids_weight+ coordination_velocity[2] * 2.0
                )
            else:
                exploration_velocity = calculate_exploration_velocity(drone)

                desired_velocity = (boids_velocity[0] * self.boids_weight+ exploration_velocity[0] * self.exploration_weight,
                    0.0,
                    boids_velocity[2] * self.boids_weight+ exploration_velocity[2] * self.exploration_weight )

            drone.desired_velocity = desired_velocity
            print(
            drone.drone_id,
            "Target:", drone.coordination_point,
            "Desired velocity:", drone.desired_velocity,
            "Max speed:", drone.max_speed
        )
        # Calculate the next positions.
        for drone in self.drones:
            new_position, new_velocity = calculate_movement(drone,drone.desired_velocity,self.step_duration_s)
            next_states.append((drone, new_position, new_velocity))
        print(
        drone.drone_id,
        "New position:", new_position,
        "New velocity:", new_velocity,
        "Delta time:", self.step_duration_s
    )
        # Apply all movements simultaneously.
        for drone, new_position, new_velocity in next_states:
            drone.position = new_position
            drone.velocity = new_velocity

    
    def get_swarm_state(self):
        """Return the current drone positions, states and coordination links."""
        drones_data = []
        for drone in self.drones:
            drones_data.append({"id": drone.drone_id,"x": float(drone.position[0]),
                "y": float(drone.position[1]),"z": float(drone.position[2]),"estado": drone.state})
        enlaces = []
        for candidate_id in self.coordination.candidates:
            members = [
                drone
                for drone in self.drones
                if drone.coordination_candidate_id == candidate_id
            ]
            if len(members) < 2:
                continue
            leader_id = self.coordination.candidates[candidate_id]["leader"]
            leader = self.drones_by_camera_id.get(leader_id)
            if leader not in members:
                leader = min(members, key=lambda drone: drone.camera_id)
            for member in members:
                if member is leader:
                    continue
                enlaces.append({
                    "origen": leader.drone_id,
                    "destino": member.drone_id
                })

        return {
            "drones": drones_data,
            "enlaces": enlaces
        }
    
    def queue_camera_observation(self, camera_id, position, packed_mask):
        """Queue a camera observation for the next simulation update."""

        if camera_id not in self.drones_by_camera_id:
            raise ValueError(f"Unknown camera id: {camera_id}")

        normalized_position = tuple(float(value) for value in position)

        if len(normalized_position) != 3 or not all(
            math.isfinite(value) for value in normalized_position
        ):
            raise ValueError("Camera position must contain three finite coordinates")

        if not isinstance(packed_mask, bytes):
            raise TypeError("packed_mask must be bytes")

        self._pending_observations.append(
            (camera_id, normalized_position, packed_mask)
        )


    def start_live(self, seed=1):
        """Start an unbounded AgentPy run."""

        if self._live_started:
            return

        self.sim_setup(steps=math.inf, seed=seed)
        self._live_started = True

    def queue_camera_observation(self, camera_id, position, packed_mask):
        """Queue one validated Unity visibility mask for the next model step."""
        camera_id = int(camera_id)
        if camera_id not in self.drones_by_camera_id:
            raise ValueError(f"Unknown camera id: {camera_id}")

        normalized_position = tuple(float(value) for value in position)
        if len(normalized_position) != 3 or not all(
            math.isfinite(value) for value in normalized_position
        ):
            raise ValueError("Camera position must contain three finite coordinates")

        mask = unpack_visibility_mask(packed_mask)
        self._pending_observations.append(
            (camera_id, normalized_position, mask)
        )

    def update(self):
        """Process camera observations and record simulation metrics."""

        while self._pending_observations:

            camera_id, position, mask = self._pending_observations.popleft()

            visible_area_m2 = self.coverage.update_visibility(
                camera_id,
                mask
            )

            self.metrics.observe_camera(
                camera_id,
                position,
                visible_area_m2
            )

            drone = self.drones_by_camera_id[camera_id]
            drone.visible_area_m2 = visible_area_m2

        self.coverage_pct = self.coverage.coverage_pct
        self.distance_total_m = self.metrics.distance_total_m
        self.elapsed_sim_s = self.metrics.elapsed_simulated_s(self.t)

        for camera_id, drone in self.drones_by_camera_id.items():

            drone.distance_traveled_m = (
                self.metrics.distances_by_drone_m.get(camera_id, 0.0)
            )

            drone.visible_area_m2 = (
                self.metrics.visible_area_by_drone_m2.get(camera_id, 0.0)
            )

        self.record([
            "coverage_pct",
            "distance_total_m",
            "elapsed_sim_s"
        ])

        for drone in self.drones:
            drone.record([
                "camera_id",
                "distance_traveled_m",
                "visible_area_m2"
            ])

    def end(self):
        if not hasattr(self, "coverage"):
            return

        self.report("coverage_pct", self.coverage_pct)
        self.report("distance_total_m", self.distance_total_m)
        self.report("elapsed_sim_s", self.elapsed_sim_s)

    def finish_live(self):
        """Stop a live run and materialize its AgentPy DataDict output."""

        if not self._live_started:
            return None

        self.running = False
        self.end()
        self.create_output()
        self._live_started = False

        return self.output
