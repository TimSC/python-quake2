"""The movers: constant and accelerated moves, plats, rotating brushes,
buttons, doors and their teams and triggers, moving water, trains, timers,
conveyors, the secret doors and the kill box."""

from types import SimpleNamespace

import numpy as np
import pytest

# imported the way the game imports the server (through the platform layer)
import quake2.platform.system  # noqa: F401
from quake2.shared.effects import EF_ANIM01, EntityEvent
from quake2.game import main
from quake2.game import combat, gibs, utils
from quake2.game.entities import func
from quake2.game.entities import misc
from quake2.game.entities import doors
from quake2.game.entities import movers
from quake2.game.entities import trains
from quake2.game.edict import SOLID_TRIGGER, SVF_MONSTER, SVF_NOCLIENT, Edict
from quake2.game.edict import FL_TEAMSLAVE
from quake2.game.state import FRAMETIME
from quake2.game.savegame.tables import names


def vec(*v):
    return np.array(v or (0, 0, 0), dtype=np.float32)


@pytest.fixture
def world(monkeypatch):
    log = []
    gi = SimpleNamespace(
        sound=lambda ent, channel, sound, *a: log.append(("sound", sound)),
        soundindex=lambda name: name, setmodel=lambda ent, name: None,
        linkentity=lambda ent: None, dprintf=lambda fmt, *a: log.append(fmt % a),
        centerprintf=lambda ent, fmt, *a: log.append(("center", fmt % a)),
        set_area_portal_state=lambda portal, open_: log.append(("portal", portal, open_)))
    level = SimpleNamespace(time=10.0, current_entity=None)
    st = SimpleNamespace(lip=0, height=0, distance=0, noise=None, pausetime=0)
    for name, value in (("gi", gi), ("level", level), ("spawn_temp", st),
                        ("coop", SimpleNamespace(value=0)),
                        ("deathmatch", SimpleNamespace(value=0)),
                        ("coop_elevator_delay", SimpleNamespace(value=1.0))):
        monkeypatch.setattr(main.game, name, value, raising=False)
    spawned, used, damaged, exploded = [], [], [], []
    targets = {}

    def spawn(game):
        ent = entity()
        spawned.append(ent)
        return ent

    monkeypatch.setattr(utils, "spawn", spawn)
    monkeypatch.setattr(utils, "use_targets",
                        lambda game, ent, activator: used.append((ent, ent.target)))
    monkeypatch.setattr(utils, "pick_target", lambda game, name: targets.get(name))
    monkeypatch.setattr(utils, "find_all", lambda game, field, match: [])
    monkeypatch.setattr(combat, "deal_damage",
                        lambda game, target, inflictor, attacker, d, p, n, damage, *a: damaged.append(
                            (target, damage)))
    monkeypatch.setattr(gibs, "become_explosion1", lambda game, x: exploded.append(x))
    return SimpleNamespace(log=log, level=level, st=st, spawned=spawned, used=used,
                           damaged=damaged, exploded=exploded, targets=targets, main=main,
                           monkeypatch=monkeypatch)


def entity(**fields):
    ent = Edict()
    ent.inuse = True
    ent.classname = "func_door"
    for name, value in fields.items():
        setattr(ent, name, value)
    return ent


def player(**fields):
    return entity(client=SimpleNamespace(), health=100, classname="player", **fields)


def run(world, ents, frames):
    """A frame at a time as the pushers move: the move, then the thinks."""
    for _ in range(frames):
        world.level.time = round(world.level.time + FRAMETIME, 3)
        for ent in ents:
            ent.s.origin += ent.velocity * FRAMETIME
            ent.s.angles += ent.avelocity * FRAMETIME
        for ent in ents:
            world.level.current_entity = ent
            if ent.nextthink and ent.nextthink <= world.level.time + 0.001:
                ent.nextthink = 0
                ent.think(main.game, ent)


def test_a_constant_speed_move(world):
    done = []
    mover = entity()
    mover.moveinfo.speed = mover.moveinfo.accel = mover.moveinfo.decel = 100
    world.level.current_entity = mover
    movers.move_calc(main.game, mover, vec(255, 0, 0), lambda game, x: done.append(x))
    # the whole frames at full speed, then the last five units in one
    assert list(mover.velocity) == [100, 0, 0] and mover.think is movers.move_final
    assert mover.nextthink == pytest.approx(12.5)
    run(world, [mover], 30)
    assert mover.s.origin == pytest.approx([255, 0, 0], abs=1e-3) and done == [mover]
    assert not mover.velocity.any()


def test_a_team_moves_in_its_masters_frame(world):
    master, slave = entity(), entity(flags=FL_TEAMSLAVE)
    slave.teammaster = master
    slave.moveinfo.speed = slave.moveinfo.accel = slave.moveinfo.decel = 100
    # from its own think, a slave starts the next frame; from the master's, now
    world.level.current_entity = slave
    movers.move_calc(main.game, slave, vec(0, 0, 50), print)
    assert slave.think is movers.move_begin and not slave.velocity.any()
    world.level.current_entity = master
    movers.move_calc(main.game, slave, vec(0, 0, 50), print)
    assert list(slave.velocity) == [0, 0, 100]


def test_an_accelerated_move_speeds_up_and_slows_down(world):
    done = []
    mover = entity()
    mover.moveinfo.speed, mover.moveinfo.accel, mover.moveinfo.decel = 20, 5, 5
    movers.move_calc(main.game, mover, vec(0, 0, -200), lambda game, x: done.append(x))
    assert mover.think is movers.accel_move_think
    speeds = []
    for _ in range(40):
        run(world, [mover], 1)
        speeds.append(-mover.velocity[2])
        if done:
            break
    assert done == [mover] and mover.s.origin == pytest.approx([0, 0, -200], abs=1e-3)
    top = speeds.index(max(speeds))
    assert speeds[:top] == sorted(speeds[:top]) and max(speeds) == 200


def test_a_plat(world):
    plat = entity(mins=vec(-64, -64, 0), maxs=vec(64, 64, 100))
    plat.s.origin[:] = (0, 0, 200)
    func.spawn_func_plat(main.game, plat)
    # it starts at the bottom: lowered by its height less the lip
    assert list(plat.pos2) == [0, 0, 108] and list(plat.s.origin) == [0, 0, 108]
    assert plat.moveinfo.state == movers.STATE_BOTTOM
    assert (plat.moveinfo.speed, plat.moveinfo.accel) == (20, 5)
    trigger = world.spawned[0]
    assert trigger.solid == SOLID_TRIGGER and trigger.enemy is plat
    assert list(trigger.mins) == [-39, -39, 8] and list(trigger.maxs) == [39, 39, 108]

    trigger.touch(main.game, trigger, entity(health=100), None, None)  # not a player
    assert plat.moveinfo.state == movers.STATE_BOTTOM
    trigger.touch(main.game, trigger, player(), None, None)
    assert plat.moveinfo.state == movers.STATE_UP
    assert ("sound", "plats/pt1_strt.wav") in world.log and plat.s.sound == "plats/pt1_mid.wav"
    while plat.moveinfo.state == movers.STATE_UP:
        run(world, [plat], 1)
    assert plat.moveinfo.state == movers.STATE_TOP and plat.s.origin[2] == pytest.approx(200)
    assert plat.think is func.plat_go_down
    # standing on it at the top: it waits
    trigger.touch(main.game, trigger, player(), None, None)
    assert plat.nextthink == world.level.time + 1


def test_a_coop_plat_waits_for_the_others(world, monkeypatch):
    monkeypatch.setattr(world.main.game, "coop", SimpleNamespace(value=1))
    plat = entity(mins=vec(-64, -64, 0), maxs=vec(64, 64, 100))
    func.spawn_func_plat(main.game, plat)
    trigger = world.spawned[0]
    trigger.touch(main.game, trigger, player(), None, None)
    assert plat.moveinfo.state == movers.STATE_BOTTOM
    assert plat.think is func.wait_and_change_think and plat.nextthink == 11.0
    run(world, [plat], 10)
    assert plat.moveinfo.state == movers.STATE_UP


def test_a_blocked_plat(world):
    plat = entity(mins=vec(-64, -64, 0), maxs=vec(64, 64, 100))
    func.spawn_func_plat(main.game, plat)
    gib = entity(classname="gib")
    plat.blocked(main.game, plat, gib)
    # not a monster or a player: destroyed, and blown up if it's still there
    assert world.damaged == [(gib, 100000)] and world.exploded == [gib]
    plat.moveinfo.state = movers.STATE_UP
    someone = player()
    plat.blocked(main.game, plat, someone)
    assert world.damaged[-1] == (someone, 2) and plat.moveinfo.state == movers.STATE_DOWN


def test_a_rotating_brush(world):
    wheel = entity(spawnflags=movers.ROTATING_START_ON | movers.ROTATING_X_AXIS
                   | movers.ROTATING_TOUCH_PAIN | movers.ROTATING_REVERSE)
    func.spawn_func_rotating(main.game, wheel)
    assert list(wheel.avelocity) == [0, 0, -100] and wheel.touch is func.rotating_touch
    someone = player()
    wheel.touch(main.game, wheel, someone, None, None)
    assert world.damaged == [(someone, 2)]
    wheel.use(main.game, wheel, None, None)
    assert not wheel.avelocity.any() and wheel.touch is None


def test_a_button(world):
    button = entity(size=vec(12, 32, 32), target="lights")
    func.spawn_func_button(main.game, button)
    # it moves its depth, less the lip
    assert list(button.pos2) == [8, 0, 0]
    assert button.touch is func.button_touch and button.moveinfo.speed == 40
    someone = player()
    button.touch(main.game, button, someone, None, None)
    assert button.moveinfo.state == movers.STATE_UP and button.activator is someone
    run(world, [button], 5)
    assert button.moveinfo.state == movers.STATE_TOP and button.s.frame == 1
    assert world.used == [(button, "lights")] and button.think is func.button_return
    run(world, [button], 40)
    assert button.moveinfo.state == movers.STATE_BOTTOM and button.s.frame == 0
    assert button.s.effects & EF_ANIM01


def door_team(world, **fields):
    pair = [entity(size=vec(64, 8, 128), team="pair", **fields) for _ in range(2)]
    for door in pair:
        doors.spawn_func_door(main.game, door)
    master, slave = pair
    master.teammaster = slave.teammaster = master
    master.teamchain = slave
    slave.flags |= FL_TEAMSLAVE
    return master, slave


def test_a_door_team_opens_together(world):
    master, slave = door_team(world, target="alarm")
    # the door slides its width (along its angle, yaw 0) less the lip
    assert list(master.pos2) == [56, 0, 0] and master.moveinfo.distance == 56
    assert master.think is doors.spawn_door_trigger
    world.level.current_entity = master
    master.use(main.game, master, None, player())
    assert master.moveinfo.state == slave.moveinfo.state == movers.STATE_UP
    assert [target for ent, target in world.used] == ["alarm", "alarm"]
    # only the master sounds
    assert world.log.count(("sound", "doors/dr1_strt.wav")) == 1
    run(world, [master, slave], 20)
    assert master.moveinfo.state == movers.STATE_TOP
    assert master.s.origin == pytest.approx([56, 0, 0])
    assert master.think is doors.door_go_down and master.nextthink > world.level.time


def test_a_toggled_door_closes_when_used(world):
    master, slave = door_team(world, spawnflags=movers.DOOR_TOGGLE)
    master.moveinfo.state = slave.moveinfo.state = movers.STATE_TOP
    master.use(main.game, master, None, player())
    assert master.moveinfo.state == slave.moveinfo.state == movers.STATE_DOWN
    slave.use(main.game, slave, None, player())  # a slave's use does nothing
    assert slave.moveinfo.state == movers.STATE_DOWN


def test_a_door_that_starts_open(world):
    door = entity(size=vec(64, 8, 128), spawnflags=movers.DOOR_START_OPEN)
    doors.spawn_func_door(main.game, door)
    assert list(door.s.origin) == [56, 0, 0] and list(door.pos2) == [0, 0, 0]
    assert list(door.moveinfo.end_origin) == [0, 0, 0]


def test_the_door_trigger(world):
    master, slave = door_team(world, spawnflags=movers.DOOR_NOMONSTER)
    master.absmin[:], master.absmax[:] = (0, 0, 0), (64, 8, 128)
    slave.absmin[:], slave.absmax[:] = (-64, 0, 0), (0, 8, 128)
    master.think(main.game, master)
    trigger = world.spawned[0]
    # around the team, 60 units wider each way across
    assert list(trigger.mins) == [-124, -60, 0] and list(trigger.maxs) == [124, 68, 128]
    assert trigger.owner is master and trigger.touch is doors.door_trigger_touch
    trigger.touch(main.game, trigger, entity(svflags=SVF_MONSTER, health=50), None, None)
    assert master.moveinfo.state == movers.STATE_BOTTOM
    trigger.touch(main.game, trigger, player(), None, None)
    assert master.moveinfo.state == movers.STATE_UP
    assert trigger.touch_debounce_time == 11.0


def test_a_team_arrives_together(world):
    master, slave = door_team(world)
    slave.moveinfo.distance = 28
    doors.calc_move_speed(main.game, master)
    # the shorter move takes the time: the longer one goes faster
    assert master.moveinfo.speed == pytest.approx(200)
    assert slave.moveinfo.speed == pytest.approx(100)
    assert master.moveinfo.accel == master.moveinfo.speed


def test_a_shootable_door(world):
    door = entity(size=vec(64, 8, 128), health=10)
    doors.spawn_func_door(main.game, door)
    assert door.die is doors.door_killed and door.max_health == 10
    assert door.think is doors.calc_move_speed
    door.health = -5
    door.die(main.game, door, None, player(), 15, vec())
    assert door.health == 10 and door.moveinfo.state == movers.STATE_UP


def test_a_locked_door_says_why(world):
    door = entity(size=vec(64, 8, 128), targetname="locked", message="Locked")
    doors.spawn_func_door(main.game, door)
    door.touch(main.game, door, player(), None, None)
    door.touch(main.game, door, player(), None, None)  # five seconds before the next
    assert world.log.count(("center", "Locked")) == 1


def test_a_rotating_door(world):
    door = entity(classname="func_door_rotating")
    doors.spawn_func_door_rotating(main.game, door)
    assert "func_door_rotating at (0 0 0) with no distance set\n" in world.log
    assert list(door.moveinfo.end_angles) == [0, 90, 0]
    world.level.current_entity = door
    door.use(main.game, door, None, player())
    run(world, [door], 20)
    assert door.s.angles == pytest.approx([0, 90, 0]) and not door.avelocity.any()
    assert door.moveinfo.state == movers.STATE_TOP


def test_moving_water_toggles(world):
    water = entity(size=vec(128, 128, 64), classname="func_water")
    water.s.angles[:] = (0, -1, 0)  # up
    doors.spawn_func_water(main.game, water)
    assert water.spawnflags & movers.DOOR_TOGGLE and water.classname == "func_door"
    assert list(water.pos2) == [0, 0, 64] and water.moveinfo.speed == 25


def train_path(world):
    corners = {
        "c1": entity(classname="path_corner", target="c2", wait=0),
        "c2": entity(classname="path_corner", target="c1", wait=2, pathtarget="bell"),
    }
    corners["c1"].s.origin[:] = (100, 0, 0)
    corners["c2"].s.origin[:] = (100, 200, 0)
    world.targets.update(corners)
    train = entity(classname="func_train", target="c1", mins=vec(-16, -16, -8))
    trains.spawn_func_train(main.game, train)
    return train, corners


def test_a_train(world):
    train, corners = train_path(world)
    assert train.think is trains.func_train_find and train.dmg == 100
    train.think(main.game, train)
    # its mins at the first corner, and starting since nothing triggers it
    assert list(train.s.origin) == [116, 16, 8] and train.think is trains.train_next
    run(world, [train], 1)
    assert train.target_ent is corners["c2"] and train.target == "c1"
    run(world, [train], 30)
    # at c2: the pathtarget fired with the corner's target put back
    assert (corners["c2"], "bell") in world.used and corners["c2"].target == "c1"
    assert train.s.origin == pytest.approx([116, 216, 8]) and train.think is trains.train_next


def test_a_teleporting_train(world):
    train, corners = train_path(world)
    corners["c1"].spawnflags = movers.PATH_TELEPORT
    train.target = "c1"
    trains.train_next(main.game, train)
    assert list(train.s.origin) == [116, 16,
                                    8] and train.s.event == EntityEvent.OTHER_TELEPORT
    assert train.target_ent is corners["c2"]
    corners["c2"].spawnflags = movers.PATH_TELEPORT
    train.target = "c1"
    trains.train_next(main.game, train)
    assert "connected teleport path_corners, see path_corner at (100 200 0)\n" in world.log


def test_a_toggled_train_stops_when_used(world):
    train, corners = train_path(world)
    train.spawnflags = movers.TRAIN_TOGGLE | movers.TRAIN_START_ON
    train.velocity[:] = (10, 0, 0)
    train.use(main.game, train, None, player())
    assert not train.spawnflags & movers.TRAIN_START_ON and not train.velocity.any()
    train.target_ent = corners["c2"]
    train.use(main.game, train, None, player())
    assert train.spawnflags & movers.TRAIN_START_ON and train.moveinfo.end_origin[1] == 216


def test_an_elevator_sends_a_standing_train(world):
    train, corners = train_path(world)
    elevator = entity(target="train", classname="trigger_elevator")
    world.targets["train"] = train
    trains.spawn_trigger_elevator(main.game, elevator)
    elevator.think(main.game, elevator)
    assert elevator.use is trains.trigger_elevator_use and elevator.svflags == SVF_NOCLIENT
    train.nextthink = 0
    elevator.use(main.game, elevator, entity(pathtarget="c2"), None)
    assert train.target_ent is corners["c2"] and train.spawnflags & movers.TRAIN_START_ON
    elevator.use(main.game, elevator, entity(), None)
    assert "elevator used with no pathtarget\n" not in world.log  # moving: ignored


def test_a_timer(world, monkeypatch):
    monkeypatch.setattr(func, "crandom", lambda game: 0.5)
    timer = entity(wait=1.0, random=2.0, target="spark", classname="func_timer")
    func.spawn_func_timer(main.game, timer)
    assert timer.random == pytest.approx(0.9)
    assert "func_timer at (0 0 0) has random >= wait\n" in world.log
    someone = player()
    timer.use(main.game, timer, None, someone)
    assert world.used == [(timer, "spark")] and timer.nextthink == pytest.approx(11.45)
    timer.use(main.game, timer, None, someone)
    assert timer.nextthink == 0


def test_a_conveyor(world):
    belt = entity()
    func.spawn_func_conveyor(main.game, belt)
    assert (belt.speed, belt.count) == (0, 100)
    belt.use(main.game, belt, None, None)
    # without TOGGLE it runs once: its speed is forgotten when it starts
    assert (belt.speed, belt.count) == (100, 0)
    belt.use(main.game, belt, None, None)
    assert belt.speed == 0


def test_a_secret_door(world):
    door = entity(size=vec(8, 64, 96), classname="func_door_secret")
    doors.spawn_func_door_secret(main.game, door)
    # back along its angle, then to the right
    assert door.pos1 == pytest.approx([0, -64, 0]) and door.pos2 == pytest.approx([8, -64, 0])
    assert door.die is doors.door_secret_die and door.classname == "func_door"
    world.level.current_entity = door
    door.die(main.game, door, None, player(), 10, vec())
    assert door.velocity.any() and door.takedamage == func.DAMAGE_NO
    run(world, [door], 2)
    door.use(main.game, door, None, None)  # moving already: nothing
    run(world, [door], 200)
    assert not door.s.origin.any() and door.takedamage


def test_a_secret_door_to_the_left(world):
    door = entity(size=vec(8, 64, 96), spawnflags=movers.SECRET_1ST_LEFT)
    doors.spawn_func_door_secret(main.game, door)
    assert door.pos1 == pytest.approx([0, 64, 0])


def test_the_kill_box(world, monkeypatch):
    killed = []
    monkeypatch.setattr(utils, "kill_box", lambda game, x: killed.append(x))
    box = entity(count=2)
    func.spawn_func_killbox(main.game, box)
    box.use(main.game, box, None, None)
    assert killed == [box] and box.think is None
    box.use(main.game, box, None, None)
    assert box.think is utils.free_edict and box.svflags == SVF_NOCLIENT


def test_the_renamed_callbacks_keep_their_saved_names():
    found = names.resolve()
    assert found["Think_AccelMove"] is movers.accel_move_think
    assert found["Use_Plat"] is func.plat_use
    assert found["Touch_DoorTrigger"] is doors.door_trigger_touch
