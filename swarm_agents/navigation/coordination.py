"""Coordination logic for the AgentPy drone model."""

import math
import time

class CoordinationManager:
    """Manages candidate assignment and multi-drone confirmation."""

    def __init__(self, drones, vote_ttl=3.0, timeout=30.0, radius=4.0):
        self.drones = drones
        self.vote_ttl = vote_ttl
        self.timeout = timeout
        self.radius = radius
        self.clock = time.monotonic
        self.started = self.clock()
        self.candidates = {}
        self.next_candidate = 1
        self.first_found = None

        self.by_camera_id = {
            drone.camera_id: drone
            for drone in drones
        }

        self.last_frames = {
            drone.camera_id: -math.inf
            for drone in drones
        }

    def _assign(self, drone, candidate_id):
        drone.coordination_candidate_id = candidate_id
        drone.state = "duda"

        candidate = self.candidates[candidate_id]
        drone.coordination_point = candidate["point"]

    def _distance_xz(self, position, point):
        return math.dist(
            (position[0], position[2]),
            point
        )

    def observe(self, camera_id, observations, captured):
        """Process observations from one drone camera."""

        if camera_id not in self.by_camera_id:
            raise ValueError(f"Unknown camera id: {camera_id}")

        now = self.clock()
        drone = self.by_camera_id[camera_id]

        if (
            captured <= self.last_frames[camera_id]
            or not 0 <= now - captured <= self.vote_ttl
        ):
            return

        self.last_frames[camera_id] = captured
        self.expire(now)

        valid = []

        for observation in observations:
            try:
                values = (
                    observation["x"],
                    observation["z"],
                    observation["confidence"],
                    observation["color_score"]
                )

                if not all(math.isfinite(value) for value in values):
                    continue

                x, z, confidence, color_score = values

                if not observation.get("match"):
                    continue

                if abs(x) > 100 or abs(z) > 100:
                    continue

                if not 0.35 <= confidence <= 1:
                    continue

                if not 0.10 <= color_score <= 1:
                    continue

                valid.append(observation)

            except (KeyError, TypeError, ValueError):
                continue

        if drone.coordination_candidate_id is not None:
            candidate = self.candidates[
                drone.coordination_candidate_id
            ]

            valid = [
                observation
                for observation in valid
                if math.dist(
                    (observation["x"], observation["z"]),
                    candidate["point"]
                ) <= self.radius
            ]

        if not valid:
            candidate_id = drone.coordination_candidate_id

            if candidate_id is not None:
                self.candidates[candidate_id]["votes"].pop(
                    camera_id,
                    None
                )

            return

        observation = max(
            valid,
            key=lambda item: (
                item["confidence"] * item["color_score"]
            )
        )

        point = (observation["x"], observation["z"])

        if drone.coordination_candidate_id is None:

            matches = [
                (math.dist(point, candidate["point"]), candidate_id)
                for candidate_id, candidate in self.candidates.items()
                if math.dist(point, candidate["point"]) <= self.radius
            ]

            if matches:
                candidate_id = min(matches)[1]

            else:
                candidate_id = self.next_candidate
                self.next_candidate += 1

                self.candidates[candidate_id] = {
                    "point": point,
                    "created": now,
                    "seen": now,
                    "votes": {},
                    "confirmed": False,
                    "leader": camera_id
                }

            self._assign(drone, candidate_id)

        candidate_id = drone.coordination_candidate_id
        candidate = self.candidates[candidate_id]

        candidate["seen"] = now

        previous = candidate["votes"].get(camera_id)

        high_confidence = (
            observation["confidence"] >= 0.65
            and observation["color_score"] >= 0.20
        )

        streak = (
            previous[1] + 1
            if previous and captured - previous[0] <= self.vote_ttl
            else 1
        )

        if high_confidence:
            candidate["votes"][camera_id] = (captured, streak)
        else:
            candidate["votes"].pop(camera_id, None)

        voters = [
            camera
            for camera, (stamp, hits) in candidate["votes"].items()
            if now - stamp <= self.vote_ttl and hits >= 2
        ]

        if len(voters) >= 2:
            candidate["confirmed"] = True

            if self.first_found is None:
                self.first_found = round(
                    now - self.started,
                    3
                )

        members = [
            member
            for member in self.drones
            if member.coordination_candidate_id == candidate_id
        ]

        if candidate["confirmed"]:
            for member in members:
                member.state = "confirmado"

        elif len(members) < 2:
            available = [
                member
                for member in self.drones
                if member.coordination_candidate_id is None
            ]

            if available:
                helper = min(
                    available,
                    key=lambda member: self._distance_xz(
                        member.position,
                        point
                    )
                )

                self._assign(helper, candidate_id)

    def expire(self, now=None):
        """Release drones assigned to expired, unconfirmed candidates."""

        if now is None:
            now = self.clock()

        for candidate_id, candidate in list(self.candidates.items()):

            if candidate["confirmed"]:
                continue

            expired = (
                now - candidate["seen"] > 8
                or now - candidate["created"] > self.timeout
            )

            if not expired:
                continue

            for drone in self.drones:
                if drone.coordination_candidate_id == candidate_id:
                    drone.coordination_candidate_id = None
                    drone.coordination_point = None
                    drone.state = "patrullando"

            del self.candidates[candidate_id]
