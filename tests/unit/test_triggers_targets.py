"""The triggers and targets: counting, keys, pushing, hurting, gravity, the exits,
light ramps, the help messages, speakers, lasers and earthquakes."""

from types import SimpleNamespace

import numpy as np
import pytest

# imported the way the game imports the server (through the platform layer)
import quake2.platform.system  # noqa: F401
from quake2.shared.effects import TempEvent
from quake2.shared.game_api import CHAN_AUTO, CHAN_RELIABLE, CHAN_VOICE
from quake2.shared.limits import MAX_ITEMS
from quake2.game import main
from quake2.game import items
from quake2.game.entities import target as g_target
from quake2.game.entities import trigger as g_trigger
from quake2.game.damage import DAMAGE_NO_PROTECTION, MOD_TRIGGER_HURT
from quake2.game.edict import SOLID_NOT, SOLID_TRIGGER, SVF_MONSTER, SVF_NOCLIENT


def vec(*values):
    return np.array(values or (0, 0, 0), dtype=np.float32)


@pytest.fixture
def game(monkeypatch):
    log = []
    gi = SimpleNamespace(
        sound=lambda ent, channel, sound, *a: log.append(("sound", channel, sound)),
        positioned_sound=lambda origin, ent, channel, sound, *a: log.append(
            ("sound", channel, sound)),
        soundindex=lambda name: name, setmodel=lambda ent, model: None,
        linkentity=lambda ent: None, centerprintf=lambda ent, fmt, *a: log.append(
            ("center", fmt % a)),
        dprintf=lambda fmt, *a: log.append(("dprint", fmt % a)),
        bprintf=lambda level, fmt, *a: log.append(("bprint", fmt % a)),
        configstring=lambda index, text: log.append(("configstring", index, text)),
        write_byte=lambda b: log.append(("byte", b)),
        write_position=lambda p: log.append(("position", tuple(p))),
        write_dir=lambda d: log.append(("dir", tuple(d))),
        multicast=lambda origin, to: log.append(("multicast", to)))
    level = SimpleNamespace(time=10.0, framenum=100, intermissiontime=0, mapname="base1")
    for module in (g_trigger, g_target):
        for name, value in (("gi", gi), ("level", level), ("coop", SimpleNamespace(value=0)),
                            ("deathmatch", SimpleNamespace(value=0)),
                            ("dmflags", SimpleNamespace(value=0)),
                            ("spawn_temp", SimpleNamespace(gravity=None, height=0, item=None,
                                                   noise=None))):
            monkeypatch.setattr(main.game, name, value, raising=False)
    freed, used, damaged = [], [], []
    for module in (g_trigger, g_target):
        monkeypatch.setattr(module.utils, "free_edict", lambda game, x: freed.append(x))
        monkeypatch.setattr(module.utils, "use_targets",
                            lambda game, ent, activator: used.append((ent, activator)))
        monkeypatch.setattr(module.combat, "deal_damage",
                            lambda game, target, inflictor, attacker, *a: damaged.append((target,
                                                                                          a)))
    return SimpleNamespace(log=log, level=level, freed=freed, used=used, damaged=damaged,
                           main=main, monkeypatch=monkeypatch)


def entity(**fields):
    s = SimpleNamespace(origin=vec(), angles=vec(), old_origin=vec(), sound=0, renderfx=0,
                        skinnum=0, frame=0, modelindex=0)
    ent = SimpleNamespace(s=s, spawnflags=0, nextthink=0.0, think=None, touch=None, use=None,
                          activator=None, wait=0, count=0, delay=0, svflags=0, flags=0, solid=0,
                          movedir=vec(), mins=vec(), maxs=vec(), size=vec(), absmin=vec(),
                          absmax=vec(), client=None, classname="thing", target=None,
                          targetname=None, message=None, health=100, takedamage=True,
                          timestamp=0.0, dmg=0, speed=0, enemy=None, groundentity=None,
                          velocity=vec(), max_health=100, inuse=True, model="*1", volume=0,
                          attenuation=0, movetype=0, noise_index=0)
    for name, value in fields.items():
        setattr(ent, name, value)
    return ent


def test_a_counter_fires_on_the_last_use(game):
    counter = entity()
    g_trigger.spawn_trigger_counter(main.game, counter)
    player = entity()
    counter.use(main.game, counter, None, player)
    assert ("center", "1 more to go...") in game.log and game.used == []
    counter.use(main.game, counter, None, player)
    assert ("center", "Sequence completed!") in game.log
    assert game.used == [(counter, player)]
    counter.use(main.game, counter, None, player)  # spent
    assert len(game.used) == 1


def player_with(inventory=None, cubes=0):
    pers = SimpleNamespace(inventory=[0] * MAX_ITEMS, power_cubes=cubes)
    for index, count in (inventory or {}).items():
        pers.inventory[index] = count
    return entity(client=SimpleNamespace(pers=pers))


def test_a_key_is_needed_and_taken(game, monkeypatch):
    key = SimpleNamespace(classname="key_blue_key", pickup_name="Blue Key")
    monkeypatch.setattr(main.game, "items", SimpleNamespace(index=lambda item: 7))
    trigger = entity(item=key, use=g_trigger.trigger_key_use, touch_debounce_time=0.0)
    player = player_with()
    g_trigger.trigger_key_use(main.game, trigger, None, player)
    assert ("center", "You need the Blue Key") in game.log and game.used == []
    player.client.pers.inventory[7] = 1
    g_trigger.trigger_key_use(main.game, trigger, None, player)
    assert player.client.pers.inventory[7] == 0 and game.used == [(trigger, player)]
    assert trigger.use is None


def test_coop_takes_the_power_cube_from_everyone(game, monkeypatch):
    game.main.game.coop.value = 1
    cube = SimpleNamespace(classname="key_power_cube", pickup_name="Power Cube")
    monkeypatch.setattr(main.game, "items", SimpleNamespace(index=lambda item: 3))
    players = [player_with({3: 2}, cubes=0b110), player_with({3: 1}, cubes=0b010),
               player_with({3: 1}, cubes=0b100)]
    monkeypatch.setattr(game.main.game, "edicts", [None, *players], raising=False)
    monkeypatch.setattr(game.main.game, "persistent", SimpleNamespace(maxclients=3), raising=False)
    g_trigger.trigger_key_use(main.game, entity(item=cube), None, players[0])
    # the activator's first cube (bit 1) goes from whoever has it
    assert [p.client.pers.power_cubes for p in players] == [0b100, 0, 0b100]
    assert [p.client.pers.inventory[3] for p in players] == [1, 0, 1]


def test_a_trigger_gravity_without_gravity_goes(game):
    trigger = entity()
    g_trigger.spawn_trigger_gravity(main.game, trigger)  # the port crashed on it
    assert game.freed == [trigger]
    game.main.game.spawn_temp.gravity = "200"
    other = entity()
    g_trigger.spawn_trigger_gravity(main.game, trigger)
    trigger.touch(main.game, trigger, other, None, None)
    assert other.gravity == 200


def test_slow_hurt_once_a_second(game):
    hurt = entity(spawnflags=g_trigger.HURT_SLOW | g_trigger.HURT_NO_PROTECTION)
    g_trigger.spawn_trigger_hurt(main.game, hurt)
    victim = entity()
    hurt.touch(main.game, hurt, victim, None, None)
    hurt.touch(main.game, hurt, victim, None, None)
    assert len(game.damaged) == 1
    args = game.damaged[0][1]
    assert args[3:] == (5, 5, DAMAGE_NO_PROTECTION, MOD_TRIGGER_HURT)
    assert ("sound", CHAN_AUTO, "world/electro.wav") in game.log  # frame 100
    game.level.time = 11.0
    hurt.touch(main.game, hurt, victim, None, None)
    assert len(game.damaged) == 2


def test_a_toggled_hurt_starts_off(game):
    hurt = entity(spawnflags=g_trigger.HURT_START_OFF | g_trigger.HURT_TOGGLE)
    g_trigger.spawn_trigger_hurt(main.game, hurt)
    assert hurt.solid == SOLID_NOT
    game.main.game.gi.box_edicts = lambda mins, maxs, out, size, area: 0
    hurt.use(main.game, hurt, None, None)
    assert hurt.solid == SOLID_TRIGGER and hurt.use is g_trigger.hurt_use
    hurt.use(main.game, hurt, None, None)
    assert hurt.solid == SOLID_NOT


def test_a_push_throws_and_whistles(game):
    push = entity(spawnflags=g_trigger.PUSH_ONCE)
    push.s.angles[:] = (0, 90, 0)
    game.monkeypatch.setattr(g_trigger.utils, "set_movedir",
                             lambda ent: ent.movedir.__setitem__(slice(None), (0, 1, 0)))
    g_trigger.spawn_trigger_push(main.game, push)
    client = SimpleNamespace(oldvelocity=vec())
    player = entity(client=client, fly_sound_debounce_time=0.0)
    push.touch(main.game, push, player, None, None)
    assert list(player.velocity) == [0, 10000, 0] and list(client.oldvelocity) == [0, 10000, 0]
    assert ("sound", CHAN_AUTO, "misc/windfly.wav") in game.log
    assert game.freed == [push]


def test_multiple_only_from_the_front(game, monkeypatch):
    trigger = entity(movedir=vec(1, 0, 0), spawnflags=g_trigger.MULTI_MONSTER)
    trigger.wait = 0.2
    monster = entity(svflags=SVF_MONSTER)
    monster.s.angles[:] = (0, 180, 0)  # facing away
    g_trigger.touch_multi(main.game, trigger, monster, None, None)
    assert game.used == []
    monster.s.angles[:] = (0, 0, 0)
    g_trigger.touch_multi(main.game, trigger, monster, None, None)
    assert game.used == [(trigger, monster)] and trigger.think is g_trigger.multi_wait
    g_trigger.touch_multi(main.game, trigger, monster, None, None)  # waiting
    assert len(game.used) == 1


def test_no_exiting_deathmatch(game, monkeypatch):
    game.main.game.deathmatch.value = 1
    world, first, second = entity(), entity(), entity()
    monkeypatch.setattr(game.main.game, "edicts", [world, first, second], raising=False)
    intermissions = []
    monkeypatch.setattr(g_target.p_hud, "begin_intermission", lambda game,
                        x: intermissions.append(x))
    exit_ = entity(map="base2")
    # the port let the first player exit
    for player in (first, second):
        g_target.use_target_changelevel(main.game, exit_, player, player)
    assert [target for target, _ in game.damaged] == [first, second] and intermissions == []
    g_target.use_target_changelevel(main.game, exit_, world, world)
    assert intermissions == [exit_]


def test_a_new_unit_clears_the_cross_level_flags(game, monkeypatch):
    world, player = entity(), entity()
    monkeypatch.setattr(game.main.game, "edicts", [world, player], raising=False)
    monkeypatch.setattr(game.main.game, "persistent", SimpleNamespace(serverflags=0x8003),
                        raising=False)
    monkeypatch.setattr(g_target.p_hud, "begin_intermission", lambda game, ent: None)
    g_target.use_target_changelevel(main.game, entity(map="*base2"), player, player)
    assert game.main.game.persistent.serverflags == 0x8000


def test_a_light_ramp_and_back(game):
    light = entity(classname="light", style=32)
    ramp = entity(message="az", speed=1.0, target="lights", spawnflags=g_target.LIGHTRAMP_TOGGLE)
    g_target.spawn_target_lightramp(main.game, ramp)
    assert ramp.movedir[2] == pytest.approx(2.5)
    ramp.enemy = light
    ramp.use(main.game, ramp, None, None)
    styles = []
    for _ in range(11):
        styles.append(game.log[-1][2])
        game.level.time = round(game.level.time + 0.1, 1)
        if ramp.nextthink:
            ramp.nextthink = 0
            ramp.think(main.game, ramp)
    assert styles[0] == "a" and styles[-1] == "z"
    assert (ramp.movedir[0], ramp.movedir[1], ramp.movedir[2]) == (25, 0, -2.5)


@pytest.mark.parametrize("message", ["a", "abc", "aa", "aZ", None])
def test_bad_light_ramps_go(game, message):
    ramp = entity(message=message, target="x", speed=1.0)
    g_target.spawn_target_lightramp(main.game, ramp)
    assert game.freed == [ramp]


def test_help_messages(game, monkeypatch):
    state = SimpleNamespace(helpmessage1="", helpmessage2="", helpchanged=0)
    monkeypatch.setattr(game.main.game, "persistent", state, raising=False)
    g_target.apply_help_message(main.game, "x" * 600, 1)
    assert len(state.helpmessage1) == 510 and state.helpchanged == 1
    g_target.apply_help_message(main.game, "Find the key", 0)
    g_target.apply_help_message(main.game, "Find the key", 0)  # no change
    assert state.helpmessage2 == "Find the key" and state.helpchanged == 2


def test_help_waits_while_the_level_loads(game, monkeypatch):
    state = SimpleNamespace(helpmessage1="", helpmessage2="", helpchanged=0)
    monkeypatch.setattr(game.main.game, "persistent", state, raising=False)
    game.level.time = 0.1
    helper = entity(message="Go", spawnflags=g_target.HELP_PRIMARY)
    g_target.use_target_help(main.game, helper, None, None)
    assert state.helpchanged == 0 and helper.nextthink == g_target.HELP_THINK_DELAY
    helper.think(main.game, helper)
    assert state.helpmessage1 == "Go" and helper.think is None


def test_speakers(game):
    game.main.game.spawn_temp.noise = "world/amb1"
    looped = entity(spawnflags=g_target.SPEAKER_LOOPED_ON)
    g_target.spawn_target_speaker(main.game, looped)
    assert looped.s.sound == "world/amb1.wav"
    looped.use(main.game, looped, None, None)
    assert looped.s.sound == 0
    reliable = entity(spawnflags=g_target.SPEAKER_RELIABLE, attenuation=-1)
    g_target.spawn_target_speaker(main.game, reliable)
    assert reliable.attenuation == 0 and reliable.volume == 1.0
    reliable.use(main.game, reliable, None, None)
    assert game.log[-1] == ("sound", CHAN_VOICE | CHAN_RELIABLE, "world/amb1.wav")


def test_a_laser_through_monsters_to_the_wall(game, monkeypatch):
    laser = entity(spawnflags=g_target.LASER_ON | 8 | 16, movedir=vec(1, 0, 0), dmg=0)
    monster = entity(svflags=SVF_MONSTER, flags=0)
    wall = entity(takedamage=False)
    hits = iter([(monster, (100, 0, 0)), (wall, (300, 0, 0))])

    def trace(start, mins, maxs, end, ignore, mask):
        hit, endpos = next(hits)
        return SimpleNamespace(ent=hit, endpos=vec(*endpos), plane=SimpleNamespace(
            normal=vec(-1, 0, 0)))

    game.main.game.gi.trace = trace
    monkeypatch.setattr(g_target.utils, "set_movedir", lambda ent: None)
    g_target.target_laser_start(main.game, laser)
    assert laser.s.skinnum == 0xF3F3F1F1  # the first colour's flag (8)
    assert [target for target, _ in game.damaged] == [monster]
    assert list(laser.s.old_origin) == [300, 0, 0]
    # sparks at the wall, once: the flag is cleared
    assert ("byte", TempEvent.LASER_SPARKS) in game.log
    assert not laser.spawnflags & g_target.LASER_SPARKS
    assert laser.svflags & SVF_NOCLIENT == 0


def test_an_earthquake_shakes_the_players_on_the_ground(game, monkeypatch):
    quake = entity(targetname="q")
    g_target.spawn_target_earthquake(main.game, quake)
    standing = entity(client=object(), groundentity=object(), mass=200)
    flying = entity(client=object(), groundentity=None, mass=200)
    monkeypatch.setattr(game.main.game, "edicts", [None, standing, flying], raising=False)
    monkeypatch.setattr(game.main.game, "exports", SimpleNamespace(num_edicts=3), raising=False)
    quake.use(main.game, quake, None, quake)
    assert quake.timestamp == 15.0
    quake.think(main.game, quake)
    assert standing.groundentity is None and standing.velocity[2] == 100
    assert flying.velocity[2] == 0
    assert quake.nextthink == pytest.approx(10.1)
    assert ("sound", CHAN_AUTO, "world/quake.wav") in game.log


def test_items_for_keys(game):
    game.main.game.spawn_temp.item = "key_blue_key"
    main.game.items.reset()
    trigger = entity(target="door")
    g_trigger.spawn_trigger_key(main.game, trigger)
    assert trigger.item.pickup_name == "Blue Key" and trigger.use is g_trigger.trigger_key_use
