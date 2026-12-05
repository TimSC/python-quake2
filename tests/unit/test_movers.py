"""The movers: constant and accelerated moves, plats, rotating brushes,
buttons, doors and their teams and triggers, moving water, trains, timers,
conveyors, the secret doors and the kill box."""

from types import SimpleNamespace

import numpy as np
import pytest

# imported the way the game imports the server (through the platform layer)
import backends.unix.system  # noqa: F401
from common.header import shared
from game import g_func
from game.header.game import SOLID_TRIGGER, SVF_MONSTER, SVF_NOCLIENT, Edict
from game.header.local import FL_TEAMSLAVE, FRAMETIME
from game.savegame.tables import names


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
    main = g_func.g_main
    for name, value in (("gi", gi), ("level", level), ("st", st),
                        ("coop", SimpleNamespace(value=0)),
                        ("deathmatch", SimpleNamespace(value=0)),
                        ("coop_elevator_delay", SimpleNamespace(value=1.0))):
        monkeypatch.setattr(main, name, value, raising=False)
    spawned, used, damaged, exploded = [], [], [], []
    targets = {}

    def spawn():
        ent = entity()
        spawned.append(ent)
        return ent

    monkeypatch.setattr(g_func.g_utils, "spawn", spawn)
    monkeypatch.setattr(g_func.g_utils, "use_targets",
                        lambda ent, activator: used.append((ent, ent.target)))
    monkeypatch.setattr(g_func.g_utils, "pick_target", targets.get)
    monkeypatch.setattr(g_func.g_utils, "find_all", lambda field, match: [])
    monkeypatch.setattr(g_func.g_combat, "deal_damage",
                        lambda target, inflictor, attacker, d, p, n, damage, *a: damaged.append(
                            (target, damage)))
    monkeypatch.setattr(g_func.g_misc, "become_explosion1", exploded.append)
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
                ent.think(ent)


def test_a_constant_speed_move(world):
    done = []
    mover = entity()
    mover.moveinfo.speed = mover.moveinfo.accel = mover.moveinfo.decel = 100
    world.level.current_entity = mover
    g_func.move_calc(mover, vec(255, 0, 0), done.append)
    # the whole frames at full speed, then the last five units in one
    assert list(mover.velocity) == [100, 0, 0] and mover.think is g_func.move_final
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
    g_func.move_calc(slave, vec(0, 0, 50), print)
    assert slave.think is g_func.move_begin and not slave.velocity.any()
    world.level.current_entity = master
    g_func.move_calc(slave, vec(0, 0, 50), print)
    assert list(slave.velocity) == [0, 0, 100]


def test_an_accelerated_move_speeds_up_and_slows_down(world):
    done = []
    mover = entity()
    mover.moveinfo.speed, mover.moveinfo.accel, mover.moveinfo.decel = 20, 5, 5
    g_func.move_calc(mover, vec(0, 0, -200), done.append)
    assert mover.think is g_func.accel_move_think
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
    g_func.spawn_func_plat(plat)
    # it starts at the bottom: lowered by its height less the lip
    assert list(plat.pos2) == [0, 0, 108] and list(plat.s.origin) == [0, 0, 108]
    assert plat.moveinfo.state == g_func.STATE_BOTTOM
    assert (plat.moveinfo.speed, plat.moveinfo.accel) == (20, 5)
    trigger = world.spawned[0]
    assert trigger.solid == SOLID_TRIGGER and trigger.enemy is plat
    assert list(trigger.mins) == [-39, -39, 8] and list(trigger.maxs) == [39, 39, 108]

    trigger.touch(trigger, entity(health=100), None, None)  # not a player
    assert plat.moveinfo.state == g_func.STATE_BOTTOM
    trigger.touch(trigger, player(), None, None)
    assert plat.moveinfo.state == g_func.STATE_UP
    assert ("sound", "plats/pt1_strt.wav") in world.log and plat.s.sound == "plats/pt1_mid.wav"
    while plat.moveinfo.state == g_func.STATE_UP:
        run(world, [plat], 1)
    assert plat.moveinfo.state == g_func.STATE_TOP and plat.s.origin[2] == pytest.approx(200)
    assert plat.think is g_func.plat_go_down
    # standing on it at the top: it waits
    trigger.touch(trigger, player(), None, None)
    assert plat.nextthink == world.level.time + 1


def test_a_coop_plat_waits_for_the_others(world, monkeypatch):
    monkeypatch.setattr(world.main, "coop", SimpleNamespace(value=1))
    plat = entity(mins=vec(-64, -64, 0), maxs=vec(64, 64, 100))
    g_func.spawn_func_plat(plat)
    trigger = world.spawned[0]
    trigger.touch(trigger, player(), None, None)
    assert plat.moveinfo.state == g_func.STATE_BOTTOM
    assert plat.think is g_func.wait_and_change_think and plat.nextthink == 11.0
    run(world, [plat], 10)
    assert plat.moveinfo.state == g_func.STATE_UP


def test_a_blocked_plat(world):
    plat = entity(mins=vec(-64, -64, 0), maxs=vec(64, 64, 100))
    g_func.spawn_func_plat(plat)
    gib = entity(classname="gib")
    plat.blocked(plat, gib)
    # not a monster or a player: destroyed, and blown up if it's still there
    assert world.damaged == [(gib, 100000)] and world.exploded == [gib]
    plat.moveinfo.state = g_func.STATE_UP
    someone = player()
    plat.blocked(plat, someone)
    assert world.damaged[-1] == (someone, 2) and plat.moveinfo.state == g_func.STATE_DOWN


def test_a_rotating_brush(world):
    wheel = entity(spawnflags=g_func.ROTATING_START_ON | g_func.ROTATING_X_AXIS
                   | g_func.ROTATING_TOUCH_PAIN | g_func.ROTATING_REVERSE)
    g_func.spawn_func_rotating(wheel)
    assert list(wheel.avelocity) == [0, 0, -100] and wheel.touch is g_func.rotating_touch
    someone = player()
    wheel.touch(wheel, someone, None, None)
    assert world.damaged == [(someone, 2)]
    wheel.use(wheel, None, None)
    assert not wheel.avelocity.any() and wheel.touch is None


def test_a_button(world):
    button = entity(size=vec(12, 32, 32), target="lights")
    g_func.spawn_func_button(button)
    # it moves its depth, less the lip
    assert list(button.pos2) == [8, 0, 0]
    assert button.touch is g_func.button_touch and button.moveinfo.speed == 40
    someone = player()
    button.touch(button, someone, None, None)
    assert button.moveinfo.state == g_func.STATE_UP and button.activator is someone
    run(world, [button], 5)
    assert button.moveinfo.state == g_func.STATE_TOP and button.s.frame == 1
    assert world.used == [(button, "lights")] and button.think is g_func.button_return
    run(world, [button], 40)
    assert button.moveinfo.state == g_func.STATE_BOTTOM and button.s.frame == 0
    assert button.s.effects & shared.EF_ANIM01


def door_team(world, **fields):
    doors = [entity(size=vec(64, 8, 128), team="pair", **fields) for _ in range(2)]
    for door in doors:
        g_func.spawn_func_door(door)
    master, slave = doors
    master.teammaster = slave.teammaster = master
    master.teamchain = slave
    slave.flags |= FL_TEAMSLAVE
    return master, slave


def test_a_door_team_opens_together(world):
    master, slave = door_team(world, target="alarm")
    # the door slides its width (along its angle, yaw 0) less the lip
    assert list(master.pos2) == [56, 0, 0] and master.moveinfo.distance == 56
    assert master.think is g_func.spawn_door_trigger
    world.level.current_entity = master
    master.use(master, None, player())
    assert master.moveinfo.state == slave.moveinfo.state == g_func.STATE_UP
    assert [target for ent, target in world.used] == ["alarm", "alarm"]
    # only the master sounds
    assert world.log.count(("sound", "doors/dr1_strt.wav")) == 1
    run(world, [master, slave], 20)
    assert master.moveinfo.state == g_func.STATE_TOP
    assert master.s.origin == pytest.approx([56, 0, 0])
    assert master.think is g_func.door_go_down and master.nextthink > world.level.time


def test_a_toggled_door_closes_when_used(world):
    master, slave = door_team(world, spawnflags=g_func.DOOR_TOGGLE)
    master.moveinfo.state = slave.moveinfo.state = g_func.STATE_TOP
    master.use(master, None, player())
    assert master.moveinfo.state == slave.moveinfo.state == g_func.STATE_DOWN
    slave.use(slave, None, player())  # a slave's use does nothing
    assert slave.moveinfo.state == g_func.STATE_DOWN


def test_a_door_that_starts_open(world):
    door = entity(size=vec(64, 8, 128), spawnflags=g_func.DOOR_START_OPEN)
    g_func.spawn_func_door(door)
    assert list(door.s.origin) == [56, 0, 0] and list(door.pos2) == [0, 0, 0]
    assert list(door.moveinfo.end_origin) == [0, 0, 0]


def test_the_door_trigger(world):
    master, slave = door_team(world, spawnflags=g_func.DOOR_NOMONSTER)
    master.absmin[:], master.absmax[:] = (0, 0, 0), (64, 8, 128)
    slave.absmin[:], slave.absmax[:] = (-64, 0, 0), (0, 8, 128)
    master.think(master)
    trigger = world.spawned[0]
    # around the team, 60 units wider each way across
    assert list(trigger.mins) == [-124, -60, 0] and list(trigger.maxs) == [124, 68, 128]
    assert trigger.owner is master and trigger.touch is g_func.door_trigger_touch
    trigger.touch(trigger, entity(svflags=SVF_MONSTER, health=50), None, None)
    assert master.moveinfo.state == g_func.STATE_BOTTOM
    trigger.touch(trigger, player(), None, None)
    assert master.moveinfo.state == g_func.STATE_UP
    assert trigger.touch_debounce_time == 11.0


def test_a_team_arrives_together(world):
    master, slave = door_team(world)
    slave.moveinfo.distance = 28
    g_func.calc_move_speed(master)
    # the shorter move takes the time: the longer one goes faster
    assert master.moveinfo.speed == pytest.approx(200)
    assert slave.moveinfo.speed == pytest.approx(100)
    assert master.moveinfo.accel == master.moveinfo.speed


def test_a_shootable_door(world):
    door = entity(size=vec(64, 8, 128), health=10)
    g_func.spawn_func_door(door)
    assert door.die is g_func.door_killed and door.max_health == 10
    assert door.think is g_func.calc_move_speed
    door.health = -5
    door.die(door, None, player(), 15, vec())
    assert door.health == 10 and door.moveinfo.state == g_func.STATE_UP


def test_a_locked_door_says_why(world):
    door = entity(size=vec(64, 8, 128), targetname="locked", message="Locked")
    g_func.spawn_func_door(door)
    door.touch(door, player(), None, None)
    door.touch(door, player(), None, None)  # five seconds before the next
    assert world.log.count(("center", "Locked")) == 1


def test_a_rotating_door(world):
    door = entity(classname="func_door_rotating")
    g_func.spawn_func_door_rotating(door)
    assert "func_door_rotating at (0 0 0) with no distance set\n" in world.log
    assert list(door.moveinfo.end_angles) == [0, 90, 0]
    world.level.current_entity = door
    door.use(door, None, player())
    run(world, [door], 20)
    assert door.s.angles == pytest.approx([0, 90, 0]) and not door.avelocity.any()
    assert door.moveinfo.state == g_func.STATE_TOP


def test_moving_water_toggles(world):
    water = entity(size=vec(128, 128, 64), classname="func_water")
    water.s.angles[:] = (0, -1, 0)  # up
    g_func.spawn_func_water(water)
    assert water.spawnflags & g_func.DOOR_TOGGLE and water.classname == "func_door"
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
    g_func.spawn_func_train(train)
    return train, corners


def test_a_train(world):
    train, corners = train_path(world)
    assert train.think is g_func.func_train_find and train.dmg == 100
    train.think(train)
    # its mins at the first corner, and starting since nothing triggers it
    assert list(train.s.origin) == [116, 16, 8] and train.think is g_func.train_next
    run(world, [train], 1)
    assert train.target_ent is corners["c2"] and train.target == "c1"
    run(world, [train], 30)
    # at c2: the pathtarget fired with the corner's target put back
    assert (corners["c2"], "bell") in world.used and corners["c2"].target == "c1"
    assert train.s.origin == pytest.approx([116, 216, 8]) and train.think is g_func.train_next


def test_a_teleporting_train(world):
    train, corners = train_path(world)
    corners["c1"].spawnflags = g_func.PATH_TELEPORT
    train.target = "c1"
    g_func.train_next(train)
    assert list(train.s.origin) == [116, 16, 8] and train.s.event == shared.EntityEvent.OTHER_TELEPORT
    assert train.target_ent is corners["c2"]
    corners["c2"].spawnflags = g_func.PATH_TELEPORT
    train.target = "c1"
    g_func.train_next(train)
    assert "connected teleport path_corners, see path_corner at (100 200 0)\n" in world.log


def test_a_toggled_train_stops_when_used(world):
    train, corners = train_path(world)
    train.spawnflags = g_func.TRAIN_TOGGLE | g_func.TRAIN_START_ON
    train.velocity[:] = (10, 0, 0)
    train.use(train, None, player())
    assert not train.spawnflags & g_func.TRAIN_START_ON and not train.velocity.any()
    train.target_ent = corners["c2"]
    train.use(train, None, player())
    assert train.spawnflags & g_func.TRAIN_START_ON and train.moveinfo.end_origin[1] == 216


def test_an_elevator_sends_a_standing_train(world):
    train, corners = train_path(world)
    elevator = entity(target="train", classname="trigger_elevator")
    world.targets["train"] = train
    g_func.spawn_trigger_elevator(elevator)
    elevator.think(elevator)
    assert elevator.use is g_func.trigger_elevator_use and elevator.svflags == SVF_NOCLIENT
    train.nextthink = 0
    elevator.use(elevator, entity(pathtarget="c2"), None)
    assert train.target_ent is corners["c2"] and train.spawnflags & g_func.TRAIN_START_ON
    elevator.use(elevator, entity(), None)
    assert "elevator used with no pathtarget\n" not in world.log  # moving: ignored


def test_a_timer(world, monkeypatch):
    monkeypatch.setattr(g_func.local, "crandom", lambda: 0.5)
    timer = entity(wait=1.0, random=2.0, target="spark", classname="func_timer")
    g_func.spawn_func_timer(timer)
    assert timer.random == pytest.approx(0.9)
    assert "func_timer at (0 0 0) has random >= wait\n" in world.log
    someone = player()
    timer.use(timer, None, someone)
    assert world.used == [(timer, "spark")] and timer.nextthink == pytest.approx(11.45)
    timer.use(timer, None, someone)
    assert timer.nextthink == 0


def test_a_conveyor(world):
    belt = entity()
    g_func.spawn_func_conveyor(belt)
    assert (belt.speed, belt.count) == (0, 100)
    belt.use(belt, None, None)
    # without TOGGLE it runs once: its speed is forgotten when it starts
    assert (belt.speed, belt.count) == (100, 0)
    belt.use(belt, None, None)
    assert belt.speed == 0


def test_a_secret_door(world):
    door = entity(size=vec(8, 64, 96), classname="func_door_secret")
    g_func.spawn_func_door_secret(door)
    # back along its angle, then to the right
    assert door.pos1 == pytest.approx([0, -64, 0]) and door.pos2 == pytest.approx([8, -64, 0])
    assert door.die is g_func.door_secret_die and door.classname == "func_door"
    world.level.current_entity = door
    door.die(door, None, player(), 10, vec())
    assert door.velocity.any() and door.takedamage == g_func.DAMAGE_NO
    run(world, [door], 2)
    door.use(door, None, None)  # moving already: nothing
    run(world, [door], 200)
    assert not door.s.origin.any() and door.takedamage


def test_a_secret_door_to_the_left(world):
    door = entity(size=vec(8, 64, 96), spawnflags=g_func.SECRET_1ST_LEFT)
    g_func.spawn_func_door_secret(door)
    assert door.pos1 == pytest.approx([0, 64, 0])


def test_the_kill_box(world, monkeypatch):
    killed = []
    monkeypatch.setattr(g_func.g_utils, "kill_box", killed.append)
    box = entity(count=2)
    g_func.spawn_func_killbox(box)
    box.use(box, None, None)
    assert killed == [box] and box.think is None
    box.use(box, None, None)
    assert box.think is g_func.g_utils.free_edict and box.svflags == SVF_NOCLIENT


def test_the_renamed_callbacks_keep_their_saved_names():
    found = names.resolve()
    assert found["Think_AccelMove"] is g_func.accel_move_think
    assert found["Use_Plat"] is g_func.plat_use
    assert found["Touch_DoorTrigger"] is g_func.door_trigger_touch
