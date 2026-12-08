import agentpy as ap
class DroneAgent(ap.Agent):
    """AgentPy counterpart of one Unity drone."""

    def setup(self):
        self.drone_id = ""
        self.camera_id = 0
        self.position = (0.0, 0.0, 0.0)
        self.velocity = (0.0, 0.0, 0.0)
        self.desired_velocity = (0.0, 0.0, 0.0)
        self.max_speed = 10.0
        self.state = "patrullando"
        self.target = None
        self.distance_traveled_m = 0.0
        self.visible_area_m2 = 0.0
        self.coordination_candidate_id = None
        self.coordination_point = None

    def step(self):
        pass
