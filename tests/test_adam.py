"""Test Plugwise module Adam related functionality."""

import asyncio
import copy
from unittest.mock import AsyncMock, MagicMock, patch

from plugwise.helper import rule_slots
from plugwise.schedule import not_writable_reason
import pytest

from aiohttp import ClientPayloadError

from .test_init import _LOGGER, TestPlugwise, pw_exceptions

SMILE_TYPE = "adam"

# Reoccuring constants
BADKAMER_SCHEMA = "Badkamer Schema"
CV_JESSIE = "CV Jessie"
GF7_WOONKAMER = "GF7  Woonkamer"
WERKDAG_SCHEMA = "Werkdag schema"
BATHROOM_RULE = "ebe3e57ec41d4d8faa927ca85c95b747"
BATHROOM_ZONE = "f871b8c4d63549319221e294e4f88074"
DAYS = {
    "monday": [{"at": "07:00", "preset": "home"}, {"at": "22:00", "setpoint": 16.5}]
}


async def _sent_schedule_state(api, loc_id, name, state):
    """Switch a schedule and return the request body sent to the gateway."""
    with patch.object(
        # pylint: disable-next=protected-access
        api._smile_api,
        "call_request",
        # pylint: disable-next=protected-access
        wraps=api._smile_api.call_request,
    ) as spy:
        await api.set_schedule_state(loc_id, name=name, state=state)
    return spy.call_args.kwargs["data"]


async def _rename(api, rule_id, name):
    """Rename a schedule, with the cached rules standing in for the gateway's."""
    # pylint: disable-next=protected-access
    with patch.object(api._smile_api, "full_xml_update"):
        await api.rename_schedule(rule_id, name)


def _rules_replaced(smile, rule_stays=True):
    """Return a request stand-in that replaces the cached rules, as an update does."""

    async def request(*_args, **_kwargs):
        # pylint: disable-next=protected-access
        rules = copy.deepcopy(smile._domain_objects)
        if not rule_stays:
            rules.remove(rules.find(f'rule[@id="{BATHROOM_RULE}"]'))
        smile._domain_objects = rules  # pylint: disable=protected-access

    return request


class TestPlugwiseAdam(TestPlugwise):  # pylint: disable=attribute-defined-outside-init
    """Tests for Adam."""

    @pytest.mark.asyncio
    async def test_connect_adam_bad_thermostat(self, caplog):
        """Test Adam with missing thermostat data."""
        self.smile_setup = "adam_bad_thermostat"

        testdata = await self.load_testdata(SMILE_TYPE, self.smile_setup)
        server, api, client = await self.connect_wrapper(raise_timeout=True)
        await self.device_test(api, "2023-12-17 00:00:01", testdata)
        assert "Thermostat data in Zone" in caplog.text

        await api.close_connection()
        await self.disconnect(server, client)

    @pytest.mark.asyncio
    async def test_connect_adam_plus_anna_new(self):
        """Test extended Adam (firmware 3.9) with Anna, Emma, Jip, and a switch-group setup."""
        self.smile_setup = "adam_plus_anna_new"

        testdata = await self.load_testdata(SMILE_TYPE, self.smile_setup)
        server, api, client = await self.connect_wrapper()
        assert api.smile.hostname == "smile000000"

        self.validate_test_basics(
            _LOGGER,
            api,
            smile_type=None,
            smile_version="3.9.0",
        )

        test_items = await self.device_test(api, "2025-10-12 00:00:01", testdata)
        assert api.gateway_id == "da224107914542988a88561b4452b0f6"
        assert self.entity_items == 287
        assert test_items == self.entity_items
        assert self.entity_list == [
            "da224107914542988a88561b4452b0f6",
            "056ee145a816487eaa69243c3280f8bf",
            "10016900610d4c7481df78c89606ef22",
            "67d73d0bd469422db25a618a5fb8eeb0",
            "e2f4322d57924fa090fbbc48b3a140dc",
            "2568cc4b9c1e401495d4741a5f89bee1",
            "1772a4ea304041adb83f357b751341ff",
            "29542b2b6a6a4169acecc15c72a599b8",
            "854f8a9b0e7e425db97f1f110e1ce4b3",
            "ad4838d7d35c4d6ea796ee12ae5aedf8",
            "14df5c4dc8cb4ba69f9d1ac0eaf7c5c6",
            "da575e9e09b947e281fb6e3ebce3b174",
            "c9293d1d68ee48fc8843c6f0dee2b6be",
            "e8ef2a01ed3b4139a53bf749204fe6b4",
            "f2bf9048bef64cc5b6d5110154e33c81",
            "f871b8c4d63549319221e294e4f88074",
        ]
        assert api.reboot
        # Each zone reads its own preset rule, not the last one in the document
        # pylint: disable-next=protected-access
        living_room = api._smile_api._presets("f2bf9048bef64cc5b6d5110154e33c81")
        # pylint: disable-next=protected-access
        bathroom = api._smile_api._presets("f871b8c4d63549319221e294e4f88074")
        assert living_room["home"] == [19.0, 22.0]
        assert bathroom["home"] == [18.0, 22.0]
        # pylint: disable-next=protected-access
        assert len(api._smile_api._preset_rule_ids("no_such_zone")) == 2
        # A zone whose own rule has no template tag still finds that rule by name
        # pylint: disable-next=protected-access
        bathroom_rule = api._smile_api._domain_objects.find(
            'rule[@id="91946f89120a44139959d6739b914679"]'
        )
        template = bathroom_rule.find("template")
        bathroom_rule.remove(template)
        # pylint: disable-next=protected-access
        assert api._smile_api._preset_rule_id("f871b8c4d63549319221e294e4f88074") == (
            "91946f89120a44139959d6739b914679"
        )
        # pylint: disable-next=protected-access
        bathroom = api._smile_api._presets("f871b8c4d63549319221e294e4f88074")
        assert bathroom["home"] == [18.0, 22.0]
        bathroom_rule.append(template)

        # pylint: disable-next=protected-access
        gateway = api._smile_api.gw_entities["da224107914542988a88561b4452b0f6"]
        schedule = gateway["schedules"]["24df4dace79a4c42a0f4750ce65d84cb"]
        assert schedule["name"] == "Weekschema"
        assert schedule["zones"] == ["f2bf9048bef64cc5b6d5110154e33c81"]
        assert set(schedule) == {"name", "zones", "days"}
        assert {"at": "21:30", "preset": "asleep"} in schedule["days"]["sunday"]
        assert {"at": "07:15", "setpoint": 18.5} in schedule["days"]["monday"]
        assert list(schedule["days"]) == [
            "monday",
            "tuesday",
            "wednesday",
            "thursday",
            "friday",
            "saturday",
            "sunday",
        ]
        for points in schedule["days"].values():
            assert [point["at"] for point in points] == sorted(
                point["at"] for point in points
            )

        def weekschema():
            """Return Weekschema as read from the cached rules."""
            # pylint: disable-next=protected-access
            return api._smile_api._schedule_rules()["24df4dace79a4c42a0f4750ce65d84cb"]

        def writable():
            """Return whether Weekschema can be written back unchanged."""
            rule = tree.find('rule[@id="24df4dace79a4c42a0f4750ce65d84cb"]')
            return not_writable_reason(rule_slots(rule)) is None

        # Settings beyond a preset or setpoint are shown, but the schedule is not writable
        # pylint: disable-next=protected-access
        tree = api._smile_api._domain_objects
        tree.find('rule[@id="24df4dace79a4c42a0f4750ce65d84cb"]/directives/when').set(
            "presence", "true"
        )
        assert {"at": "21:30", "presence": "true", "preset": "asleep"} in weekschema()[
            "days"
        ]["tuesday"]
        assert not writable()
        # A slot without a readable start is left out and makes the schedule not writable
        first_when = tree.find(
            'rule[@id="24df4dace79a4c42a0f4750ce65d84cb"]/directives/when'
        )
        del first_when.attrib["presence"]
        first_when.set("time", "tu 21:30:00")
        assert "21:30" not in [p["at"] for p in weekschema()["days"]["tuesday"]]
        assert not writable()
        first_when.set("time", "[tu 21:30,we 07:15)")
        assert writable()
        # A setpoint that is not a finite number is kept as text
        setpoint_then = tree.find(
            'rule[@id="24df4dace79a4c42a0f4750ce65d84cb"]/directives/when/then[@setpoint]'
        )
        original_setpoint = setpoint_then.get("setpoint")
        for text in ("warm", "NaN", "-Infinity", "1e999"):
            setpoint_then.set("setpoint", text)
            points = [p for day in weekschema()["days"].values() for p in day]
            assert text in [point.get("setpoint") for point in points]
            assert not writable()
        setpoint_then.set("setpoint", original_setpoint)
        assert writable()

        assert await self.tinker_preset_temperature(
            api, "f2bf9048bef64cc5b6d5110154e33c81"
        )
        # pylint: disable-next=protected-access
        living_room = api._smile_api._presets("f2bf9048bef64cc5b6d5110154e33c81")
        assert living_room["home"] == [20.5, 22.0]
        # The gateway replaces the whole directive set, so all presets must be sent
        with patch.object(
            # pylint: disable-next=protected-access
            api._smile_api,
            "call_request",
            # pylint: disable-next=protected-access
            wraps=api._smile_api.call_request,
        ) as spy:
            await api.set_number(
                "f2bf9048bef64cc5b6d5110154e33c81", "away_preset_temperature", 16.0
            )
        sent = spy.call_args.kwargs["data"]
        assert sent.count("<when preset=") == 5
        assert 'heating_setpoint="20.5"' in sent
        assert 'heating_setpoint="16.0"' in sent
        # Without cooling, heating may go above the stored cooling setpoint
        await api.set_number(
            "f2bf9048bef64cc5b6d5110154e33c81", "home_preset_temperature", 22.5
        )
        # The heater has no zone with a preset rule of its own
        assert not await self.tinker_preset_temperature(
            api, "056ee145a816487eaa69243c3280f8bf"
        )
        with pytest.raises(pw_exceptions.PlugwiseError):
            await api.set_number(
                "f2bf9048bef64cc5b6d5110154e33c81",
                "away_preset_temperature",
                16.0,
                setpoint="bogus",
            )

        # A preset write keeps every attribute and escapes the values
        # pylint: disable-next=protected-access
        tree = api._smile_api._domain_objects
        living_rule = 'rule[@id="021e3f453589448e891d29f195fbcaf0"]/directives/when'
        tree.find(living_rule).set("presence", "a&b")
        with patch.object(
            # pylint: disable-next=protected-access
            api._smile_api,
            "call_request",
            # pylint: disable-next=protected-access
            wraps=api._smile_api.call_request,
        ) as spy:
            await api.set_number(
                "f2bf9048bef64cc5b6d5110154e33c81", "away_preset_temperature", 16.0
            )
        assert 'presence="a&amp;b"' in spy.call_args.kwargs["data"]

        # Simultaneous preset writes on one zone keep both changes
        with patch.object(
            # pylint: disable-next=protected-access
            api._smile_api,
            "call_request",
            # pylint: disable-next=protected-access
            wraps=api._smile_api.call_request,
        ) as spy:
            await asyncio.gather(
                api.set_number(
                    "f2bf9048bef64cc5b6d5110154e33c81", "home_preset_temperature", 21.0
                ),
                api.set_number(
                    "f2bf9048bef64cc5b6d5110154e33c81", "away_preset_temperature", 15.5
                ),
            )
        sent = spy.call_args.kwargs["data"]
        assert 'heating_setpoint="21.0"' in sent
        assert 'heating_setpoint="15.5"' in sent

        # A preset rule with an incomplete switch point is not written
        bathroom_rule = 'rule[@id="91946f89120a44139959d6739b914679"]/directives/when'
        tree.find(bathroom_rule).remove(tree.find(f"{bathroom_rule}/then"))
        with pytest.raises(pw_exceptions.PlugwiseError):
            await api.set_number(
                "f871b8c4d63549319221e294e4f88074", "home_preset_temperature", 19.0
            )

        result = await self.tinker_thermostat(
            api,
            "f2bf9048bef64cc5b6d5110154e33c81",
            good_schedules=["Weekschema", "Badkamer", "Test"],
        )
        assert result

        # Special test-case for turning a schedule off based on only the location id.
        await api.set_schedule_state("f2bf9048bef64cc5b6d5110154e33c81", None, "off")

        # Special test-case for turning a schedule off for a location via the option "off".
        await api.set_schedule_state("f2bf9048bef64cc5b6d5110154e33c81", "off", "on")

        # Special test-case for setting a schedule to an invalid state.
        with pytest.raises(pw_exceptions.PlugwiseError):
            await api.set_schedule_state(
                "f2bf9048bef64cc5b6d5110154e33c81", "Weekschema", "eco"
            )

        # bad schedule-state test
        result = await self.tinker_thermostat_schedule(
            api,
            "f2bf9048bef64cc5b6d5110154e33c81",
            "bad",
            good_schedules=["Badkamer"],
            single=True,
        )
        assert result

        api._schedule_old_states["f2bf9048bef64cc5b6d5110154e33c81"]["Badkamer"] = "off"
        result_1 = await self.tinker_thermostat_schedule(
            api,
            "f2bf9048bef64cc5b6d5110154e33c81",
            "on",
            good_schedules=["Badkamer"],
            single=True,
        )
        result_2 = await self.tinker_thermostat_schedule(
            api,
            "f2bf9048bef64cc5b6d5110154e33c81",
            "on",
            good_schedules=["Badkamer"],
            single=True,
        )
        assert result_1 and result_2

        # Writing slots keeps presence on <when>
        # pylint: disable-next=protected-access
        tree = api._smile_api._domain_objects
        weekschema_rule = tree.find('rule[@id="24df4dace79a4c42a0f4750ce65d84cb"]')
        weekschema_rule.find("directives/when").set("presence", "true")
        # pylint: disable-next=protected-access
        sent = api._smile_api._schedule_directives(rule_slots(weekschema_rule))
        assert '<when time="[tu 21:30,we 07:15)" presence="true">' in sent
        assert await self.tinker_schedule_write(
            api, "24df4dace79a4c42a0f4750ce65d84cb", "021e3f453589448e891d29f195fbcaf0"
        )
        # pylint: disable-next=protected-access
        assert (
            "24df4dace79a4c42a0f4750ce65d84cb" not in api._smile_api._schedule_rules()
        )
        # A renamed schedule can be switched on by its new name before the next update
        await _rename(api, "e497d6c3572540008daa9d3ec9d500cd", "Zomer")
        await api.set_schedule_state(
            "f871b8c4d63549319221e294e4f88074", name="Zomer", state="on"
        )
        # pylint: disable-next=protected-access
        zomer = api._smile_api._schedule_rules()["e497d6c3572540008daa9d3ec9d500cd"]
        assert zomer["name"] == "Zomer"
        assert zomer["zones"] == ["f871b8c4d63549319221e294e4f88074"]

        # Exercise switching the schedule off and on again
        bathroom_zone = "f871b8c4d63549319221e294e4f88074"
        await api.set_schedule_state(bathroom_zone, "Badkamer", "on")
        await api.set_schedule_state(bathroom_zone, "Badkamer", "off")

        # Switching on attaches the zone once
        # pylint: disable-next=protected-access
        tree = api._smile_api._domain_objects
        sent = await _sent_schedule_state(api, bathroom_zone, "Badkamer", "on")
        assert sent.count(bathroom_zone) == 1
        badkamer_zones = tree.findall(
            'rule[@id="ebe3e57ec41d4d8faa927ca85c95b747"]/contexts/context/zone/location'
        )
        assert bathroom_zone in [zone.get("id") for zone in badkamer_zones]
        assert len(badkamer_zones) == len({zone.get("id") for zone in badkamer_zones})

        # A renamed schedule can be switched off by its new name
        await _rename(api, BATHROOM_RULE, "Bad")
        await api.set_schedule_state(bathroom_zone, name="Bad", state="off")
        assert not tree.findall(
            f'rule[@id="ebe3e57ec41d4d8faa927ca85c95b747"]/contexts/context/zone/location[@id="{bathroom_zone}"]'
        )
        # Switching off an already detached schedule sends nothing
        # pylint: disable-next=protected-access
        with patch.object(api._smile_api, "call_request") as request:
            await api.set_schedule_state(bathroom_zone, "Bad", "off")
        request.assert_not_awaited()

        # A schedule sharing its name with another rule still writes to the schedule
        preset_rule = tree.find('rule[@id="021e3f453589448e891d29f195fbcaf0"]')
        collision = copy.deepcopy(preset_rule)
        collision.set("id", "f" * 32)
        collision.find("name").text = "Bad"
        tree.insert(0, collision)
        sent = await _sent_schedule_state(api, bathroom_zone, "Bad", "on")
        assert "ebe3e57ec41d4d8faa927ca85c95b747" in sent
        assert "f" * 32 not in sent
        # A name carried only by a non-schedule rule is not a schedule name
        with pytest.raises(pw_exceptions.PlugwiseError):
            await api.set_schedule_state(bathroom_zone, "Thermostat presets", "on")
        # A name holding '"' is accepted, and the lookup by name still finds its rule
        await _rename(api, BATHROOM_RULE, 'Kid"s room')
        sent = await _sent_schedule_state(api, bathroom_zone, 'Kid"s room', "off")
        assert "ebe3e57ec41d4d8faa927ca85c95b747" in sent
        # A name holding ']]>' would end the CDATA block the name is written in
        with pytest.raises(pw_exceptions.PlugwiseError):
            await api.set_schedule_state(bathroom_zone, "Bad ]]> name", "on")
        tree.remove(collision)

        switch_change = await self.tinker_switch(
            api,
            "e8ef2a01ed3b4139a53bf749204fe6b4",
            ["2568cc4b9c1e401495d4741a5f89bee1", "29542b2b6a6a4169acecc15c72a599b8"],
        )
        assert switch_change
        # Test relay without lock-attribute
        switch_change = await self.tinker_switch(
            api,
            "854f8a9b0e7e425db97f1f110e1ce4b3",
        )
        assert not switch_change
        switch_change = await self.tinker_switch(
            api,
            "2568cc4b9c1e401495d4741a5f89bee1",
        )
        assert not switch_change
        switch_change = await self.tinker_switch(
            api,
            "2568cc4b9c1e401495d4741a5f89bee1",
            model="lock",
        )
        assert switch_change

        assert await self.tinker_switch_bad_input(
            api,
            "854f8a9b0e7e425db97f1f110e1ce4b3",
        )

        tinkered = await self.tinker_dhw_mode(
            api, "056ee145a816487eaa69243c3280f8bf", "select_dhw_mode", 2
        )
        assert not tinkered

        tinkered = await self.tinker_gateway_mode(api)
        assert not tinkered

        tinkered = await self.tinker_regulation_mode(api)
        assert not tinkered

        tinkered = await self.tinker_actuator_temp(api)
        assert not tinkered

        assert not await self.tinker_zone_profile(
            api,
            "f2bf9048bef64cc5b6d5110154e33c81",
        )

        # Now change some data and change directory reading xml from
        # emulating reading newer dataset after an update_interval
        testdata_updated = await self.load_testdata(
            SMILE_TYPE, f"{self.smile_setup}_UPDATED_DATA"
        )
        self.smile_setup = "updated/adam_plus_anna_new"
        await self.device_test(
            api, "2022-01-16 00:00:01", testdata_updated, initialize=False
        )

        # Simulate receiving no xml-data after a requesting a reboot of the gateway
        self.smile_setup = "reboot/adam_plus_anna_new"
        try:
            await self.device_test(api, initialize=False)
        except pw_exceptions.PlugwiseError as err:
            _LOGGER.debug(
                f"Receiving no data after a reboot is properly handled: {err}"
            )

        # Simulate receiving xml-data with <error>
        self.smile_setup = "error/adam_plus_anna_new"
        try:
            await self.device_test(api, initialize=False)
        except pw_exceptions.ResponseError:
            _LOGGER.debug("Receiving error-data from the Gateway")

        await api.close_connection()
        await self.disconnect(server, client)

        self.smile_setup = "adam_plus_anna_new"
        testdata = await self.load_testdata(SMILE_TYPE, self.smile_setup)
        server, api, client = await self.connect_wrapper(raise_timeout=True)
        await self.device_test(api, "2023-12-17 00:00:01", testdata, skip_testing=True)

        tinkered = await self.tinker_actuator_temp(api, unhappy=True)
        assert tinkered

        tinkered = await self.tinker_gateway_mode(api, unhappy=True)
        assert tinkered

        tinkered = await self.tinker_regulation_mode(api, unhappy=True)
        assert tinkered

        assert await self.tinker_zone_profile(
            api,
            "f2bf9048bef64cc5b6d5110154e33c81",
            unhappy=True,
        )

        assert await self.tinker_preset_temperature(
            api, "f2bf9048bef64cc5b6d5110154e33c81", unhappy=True
        )
        assert await self.tinker_schedule_write(
            api,
            "24df4dace79a4c42a0f4750ce65d84cb",
            "021e3f453589448e891d29f195fbcaf0",
            unhappy=True,
        )

        await api.close_connection()
        await self.disconnect(server, client)

    async def _connect_for_schedule_writes(self):
        """Connect to an Adam that accepts writes and collect its schedule states."""
        self.smile_setup = "adam_plus_anna_new"
        server, api, client = await self.connect(self.setup_app)
        await api.async_update()
        return server, api, client

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("element", "attributes", "reason"),
        [
            ("", {"presence": "true"}, "other_settings"),
            ("", {"preset": "away"}, "other_settings"),
            ("", {"time": "[mo 07:00,mo 21:00)"}, "gap"),
            ("", {"time": "[mo 07:00,xx 22:00)"}, "unreadable_slots"),
            ("", {"time": "mo 07:00"}, "unreadable_slots"),
            (
                "/then",
                {"heating_setpoint": "24", "cooling_setpoint": "20"},
                "unreadable_slots",
            ),
        ],
    )
    async def test_adam_schedule_not_writable(self, element, attributes, reason):
        """Test that a schedule that is not writable keeps its days but can still be renamed."""
        server, api, client = await self._connect_for_schedule_writes()
        # pylint: disable-next=protected-access
        smile = api._smile_api
        tree = smile._domain_objects  # pylint: disable=protected-access
        target = tree.find(
            f'rule[@id="{BATHROOM_RULE}"]/directives/when[@time="[mo 07:00,mo 22:00)"]{element}'
        )
        for attribute, value in attributes.items():
            target.set(attribute, value)
        rule = tree.find(f'rule[@id="{BATHROOM_RULE}"]')
        assert not_writable_reason(rule_slots(rule)) == reason

        with (
            patch.object(smile, "full_xml_update"),
            patch.object(smile, "call_request") as request,
        ):
            with pytest.raises(pw_exceptions.ScheduleNotWritableError) as err:
                await api.set_schedule_days(BATHROOM_RULE, DAYS)
            assert err.value.reason == reason
            request.assert_not_called()
            if reason == "other_settings":
                days_from_gateway = {
                    "monday": smile._schedule_rules()[BATHROOM_RULE]["days"]["monday"]
                }
                with pytest.raises(pw_exceptions.ScheduleNotWritableError) as err:
                    await api.set_schedule_days(BATHROOM_RULE, days_from_gateway)
                assert err.value.reason == reason
                request.assert_not_called()
            # Nothing to change sends nothing, but no days at all is a mistake
            await api.set_schedule_days(BATHROOM_RULE, {})
            for no_days in (None, []):
                with pytest.raises(pw_exceptions.InvalidScheduleError):
                    await api.set_schedule_days(BATHROOM_RULE, no_days)
            request.assert_not_called()
            # A rename leaves the time slots alone
            await api.rename_schedule(BATHROOM_RULE, "Bad")
        sent = request.call_args.kwargs["data"]
        assert "<name><![CDATA[Bad]]></name>" in sent
        assert "<directives>" not in sent

        await api.close_connection()
        await self.disconnect(server, client)

    @pytest.mark.asyncio
    async def test_adam_schedule_days_written(self):
        """Test that a day change sends the whole week, with each end at the next start."""
        server, api, client = await self._connect_for_schedule_writes()
        # pylint: disable-next=protected-access
        smile = api._smile_api
        with patch.object(smile, "call_request") as request:
            await api.set_schedule_days(BATHROOM_RULE, DAYS)
        sent = request.call_args.kwargs["data"]
        assert '<when time="[mo 07:00,mo 22:00)"><then preset="home"/></when>' in sent
        assert '<when time="[mo 22:00,tu 07:00)"><then setpoint="16.5"/></when>' in sent
        # Tuesday is kept, and Sunday's last slot runs into Monday's first
        assert '<when time="[tu 07:00,tu 22:00)"><then preset="home"/></when>' in sent
        assert '<when time="[su 22:00,mo 07:00)">' in sent
        # The cached rule shows the new days before the next update
        days = smile._schedule_rules()[BATHROOM_RULE]["days"]  # pylint: disable=protected-access
        assert days["monday"] == DAYS["monday"]

        await api.close_connection()
        await self.disconnect(server, client)

    @pytest.mark.asyncio
    async def test_adam_created_schedule_name_is_taken(self):
        """Test that a second schedule with a just created name is refused."""
        server, api, client = await self._connect_for_schedule_writes()
        # pylint: disable-next=protected-access
        smile = api._smile_api
        tree = smile._domain_objects  # pylint: disable=protected-access
        created = copy.deepcopy(tree.find(f'rule[@id="{BATHROOM_RULE}"]'))
        created_id = "a" * 32
        created.set("id", created_id)
        created.find("name").text = "Nieuw"

        def read_rules():
            """Expose the created rule only after the POST."""
            if request.await_count and tree.find(f'rule[@id="{created_id}"]') is None:
                tree.append(created)

        with (
            patch.object(smile, "call_request") as request,
            patch.object(smile, "full_xml_update", side_effect=read_rules) as refresh,
        ):
            await api.create_schedule("Nieuw", DAYS)
            with pytest.raises(pw_exceptions.PlugwiseError):
                await api.create_schedule("Nieuw", DAYS)

        request.assert_awaited_once()
        assert refresh.await_count == 3

        await api.close_connection()
        await self.disconnect(server, client)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("method", ["put", "post", "delete"])
    async def test_adam_rejected_write_raises(self, method):
        """Test that a write the gateway rejects raises, even with an XML body."""
        server, api, client = await self._connect_for_schedule_writes()
        resp = MagicMock(status=500, text=AsyncMock(return_value="<errors/>"))
        with pytest.raises(pw_exceptions.ResponseError):
            await api._request_validate(resp, method)  # pylint: disable=protected-access
        # The unread response is closed, so its connection is not held
        resp.close.assert_called_once()

        await api.close_connection()
        await self.disconnect(server, client)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("state", ["on", "off"])
    async def test_adam_rejected_state_write_keeps_contexts(self, state):
        """Test that a rejected schedule state write leaves the cached zones alone."""
        server, api, client = await self._connect_for_schedule_writes()
        # pylint: disable-next=protected-access
        smile = api._smile_api
        tree = smile._domain_objects  # pylint: disable=protected-access
        locator = f'rule[@id="{BATHROOM_RULE}"]/contexts/context/zone/location'
        # Make the requested state differ from the cached one, so a request is sent
        old_state = "off" if state == "on" else "on"
        smile._schedule_old_states[BATHROOM_ZONE]["Badkamer"] = old_state  # pylint: disable=protected-access
        # Start from the opposite attachment, so the write would change the zones
        contexts = tree.find(f'rule[@id="{BATHROOM_RULE}"]/contexts')
        smile._edit_contexts(contexts, BATHROOM_ZONE, old_state)  # pylint: disable=protected-access
        before = [zone.get("id") for zone in tree.findall(locator)]
        assert (BATHROOM_ZONE in before) is (state == "off")

        with (
            patch.object(
                smile, "call_request", side_effect=pw_exceptions.ResponseError
            ) as request,
            pytest.raises(pw_exceptions.ResponseError),
        ):
            await api.set_schedule_state(BATHROOM_ZONE, name="Badkamer", state=state)
        request.assert_awaited_once()
        assert [zone.get("id") for zone in tree.findall(locator)] == before
        # pylint: disable-next=protected-access
        assert smile._schedule_old_states[BATHROOM_ZONE]["Badkamer"] == old_state

        await api.close_connection()
        await self.disconnect(server, client)

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "error",
        [pw_exceptions.ConnectionFailedError, TimeoutError, ClientPayloadError],
    )
    async def test_adam_created_schedule_survives_a_failed_read(self, error):
        """Test that a create succeeds when the read after it fails, and the name stays taken."""
        server, api, client = await self._connect_for_schedule_writes()
        # pylint: disable-next=protected-access
        smile = api._smile_api
        tree = smile._domain_objects  # pylint: disable=protected-access
        created = copy.deepcopy(tree.find(f'rule[@id="{BATHROOM_RULE}"]'))
        created_id = "a" * 32
        created.set("id", created_id)
        created.find("name").text = "Nieuw"
        other = smile._schedule_rules()  # pylint: disable=protected-access
        other_rule = next(rule_id for rule_id in other if rule_id != BATHROOM_RULE)

        def read_rules():
            """Add the created rule to the cached rules, as a working read does."""
            if tree.find(f'rule[@id="{created_id}"]') is None:
                tree.append(created)
            smile._rules_stale = False  # pylint: disable=protected-access

        with (
            patch.object(smile, "call_request") as request,
            patch.object(
                smile, "full_xml_update", side_effect=[None, error]
            ) as refresh,
        ):
            await api.create_schedule("Nieuw", DAYS)
            assert smile._rules_stale  # pylint: disable=protected-access
            refresh.side_effect = read_rules
            # A rename and a create both check the name against the gateway again
            with pytest.raises(pw_exceptions.PlugwiseError):
                await api.rename_schedule(other_rule, "Nieuw")
            with pytest.raises(pw_exceptions.PlugwiseError):
                await api.create_schedule("Nieuw", DAYS)
        request.assert_awaited_once()
        assert refresh.await_count == 4

        await api.close_connection()
        await self.disconnect(server, client)

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "error",
        [pw_exceptions.ConnectionFailedError, TimeoutError, ClientPayloadError],
    )
    async def test_adam_failed_pre_create_read_prevents_write(self, error):
        """Test that a failed pre-create refresh prevents the POST."""
        server, api, client = await self._connect_for_schedule_writes()
        # pylint: disable-next=protected-access
        smile = api._smile_api

        with (
            patch.object(smile, "call_request") as request,
            patch.object(smile, "full_xml_update", side_effect=error) as refresh,
            pytest.raises(error),
        ):
            await api.create_schedule("Nieuw", DAYS)

        refresh.assert_awaited_once()
        request.assert_not_awaited()

        await api.close_connection()
        await self.disconnect(server, client)

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "error",
        [
            pw_exceptions.ConnectionFailedError,
            pw_exceptions.ResponseError,
            TimeoutError,
        ],
    )
    async def test_adam_ambiguous_create_refreshes_rules(self, error):
        """Test a create without an answer is not retried, and the next change reads the rules."""
        server, api, client = await self._connect_for_schedule_writes()
        # pylint: disable-next=protected-access
        smile = api._smile_api

        with (
            patch.object(smile, "call_request", side_effect=error) as request,
            patch.object(smile, "full_xml_update") as refresh,
        ):
            with pytest.raises(error):
                await api.create_schedule("Nieuw", DAYS)
            request.assert_awaited_once()
            assert request.call_args.kwargs["retry"] == 0
            # Only the read before the create: the caller gets the error right away
            refresh.assert_awaited_once()

            request.side_effect = None
            await api.delete_schedule(BATHROOM_RULE)
            assert refresh.await_count == 2

        await api.close_connection()
        await self.disconnect(server, client)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("rule_stays", [True, False])
    async def test_adam_schedule_writes_survive_an_update(self, rule_stays):
        """Test writes during which an update replaces the cached rules."""
        server, api, client = await self._connect_for_schedule_writes()
        # pylint: disable-next=protected-access
        smile = api._smile_api

        with patch.object(
            smile, "call_request", side_effect=_rules_replaced(smile, rule_stays)
        ):
            await api.set_schedule_days(BATHROOM_RULE, DAYS)
            await api.rename_schedule(BATHROOM_RULE, "Bad")
            tree = smile._domain_objects  # pylint: disable=protected-access
            rule = tree.find(f'rule[@id="{BATHROOM_RULE}"]')
            assert (rule is not None) is rule_stays
            assert rule is None or rule.findtext("name") == "Bad"

        await api.close_connection()
        await self.disconnect(server, client)

    @pytest.mark.asyncio
    async def test_adam_poll_cannot_restore_an_old_schedule_name(self):
        """Test that a stale poll cannot overwrite a completed schedule rename."""
        server, api, client = await self._connect_for_schedule_writes()
        # pylint: disable-next=protected-access
        smile = api._smile_api
        stale_rules = copy.deepcopy(smile._domain_objects)  # pylint: disable=protected-access
        poll_started = asyncio.Event()
        release_poll = asyncio.Event()
        original_request = smile._request  # pylint: disable=protected-access
        calls = 0

        async def delayed_request(*args, **kwargs):
            """Hold the polling read while a rename is attempted."""
            nonlocal calls
            calls += 1
            if calls == 1:
                poll_started.set()
                await release_poll.wait()
                return stale_rules
            return await original_request(*args, **kwargs)

        with (
            patch.object(smile, "_request", side_effect=delayed_request),
            patch.object(smile, "call_request"),
        ):
            poll = asyncio.create_task(smile.async_update())
            await poll_started.wait()
            rename = asyncio.create_task(smile.rename_schedule(BATHROOM_RULE, "Bad"))
            await asyncio.wait({rename}, timeout=0.1)
            release_poll.set()
            await asyncio.gather(poll, rename)

        rule = smile._domain_objects.find(  # pylint: disable=protected-access
            f'rule[@id="{BATHROOM_RULE}"]'
        )
        assert rule.findtext("name") == "Bad"

        await api.close_connection()
        await self.disconnect(server, client)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("rule_stays", [True, False])
    async def test_adam_delete_survives_an_update(self, rule_stays):
        """Test a delete during which an update replaces the cached rules."""
        server, api, client = await self._connect_for_schedule_writes()
        # pylint: disable-next=protected-access
        smile = api._smile_api
        states = smile._schedule_old_states[BATHROOM_ZONE]  # pylint: disable=protected-access
        states["Badkamer"] = "on"

        with patch.object(
            smile, "call_request", side_effect=_rules_replaced(smile, rule_stays)
        ):
            await api.delete_schedule(BATHROOM_RULE)

        tree = smile._domain_objects  # pylint: disable=protected-access
        assert tree.find(f'rule[@id="{BATHROOM_RULE}"]') is None
        assert "Badkamer" not in states

        await api.close_connection()
        await self.disconnect(server, client)

    @pytest.mark.asyncio
    async def test_adam_create_waits_for_a_current_read(self):
        """Test that a create is refused while the rules cannot be read again."""
        server, api, client = await self._connect_for_schedule_writes()
        # pylint: disable-next=protected-access
        smile = api._smile_api
        smile._rules_stale = True  # pylint: disable=protected-access

        with (
            patch.object(
                smile,
                "full_xml_update",
                side_effect=pw_exceptions.ConnectionFailedError,
            ),
            patch.object(smile, "call_request") as request,
            pytest.raises(pw_exceptions.ConnectionFailedError),
        ):
            await api.create_schedule("Nieuw", DAYS)
        request.assert_not_called()
        assert smile._rules_stale  # pylint: disable=protected-access

        await api.close_connection()
        await self.disconnect(server, client)

    @pytest.mark.asyncio
    async def test_adam_renamed_schedule_keeps_its_state(self):
        """Test switching on a schedule that was renamed and switched off in between."""
        server, api, client = await self._connect_for_schedule_writes()

        await api.set_schedule_state(BATHROOM_ZONE, name="Badkamer", state="on")
        await _rename(api, BATHROOM_RULE, "Bad")
        await api.set_schedule_state(BATHROOM_ZONE, name="Bad", state="off")
        await _rename(api, BATHROOM_RULE, "Badkamer")

        sent = await _sent_schedule_state(api, BATHROOM_ZONE, "Badkamer", "on")
        assert BATHROOM_ZONE in sent

        await api.close_connection()
        await self.disconnect(server, client)

    @pytest.mark.asyncio
    async def test_adam_deleted_schedule_leaves_no_state(self):
        """Test switching on a schedule after deleting another one with its name."""
        server, api, client = await self._connect_for_schedule_writes()
        # pylint: disable-next=protected-access
        smile = api._smile_api
        states = smile._schedule_old_states[BATHROOM_ZONE]  # pylint: disable=protected-access
        states["Badkamer"] = "on"
        await api.set_schedule_state(BATHROOM_ZONE, name="Badkamer", state="off")

        tree = smile._domain_objects  # pylint: disable=protected-access
        remaining = tree.find(f'rule[@id="{BATHROOM_RULE}"]')
        remaining.find("active").text = "true"
        duplicate = copy.deepcopy(remaining)
        duplicate.set("id", "a" * 32)
        tree.insert(0, duplicate)
        states["Badkamer"] = "on"

        await api.delete_schedule("a" * 32)

        sent = await _sent_schedule_state(api, BATHROOM_ZONE, "Badkamer", "on")
        assert BATHROOM_RULE in sent
        assert BATHROOM_ZONE in sent

        await api.close_connection()
        await self.disconnect(server, client)

    @pytest.mark.asyncio
    async def test_connect_adam_plus_anna_new_regulation_off(self):
        """Test regultaion_mode off with control_state key missing for Adam."""
        self.smile_setup = "adam_plus_anna_new_regulation_off"

        testdata = await self.load_testdata(SMILE_TYPE, self.smile_setup)
        server, api, client = await self.connect_wrapper()
        assert api.smile.hostname == "smile000000"

        await self.device_test(api, "2023-12-17 00:00:01", testdata)

        await api.close_connection()
        await self.disconnect(server, client)

    @pytest.mark.asyncio
    async def test_connect_adam_zone_per_device(self):
        """Test an extensive setup of Adam with a zone per device."""
        self.smile_setup = "adam_zone_per_device"

        testdata = await self.load_testdata(SMILE_TYPE, self.smile_setup)
        server, api, client = await self.connect_wrapper()
        assert api.smile.hostname == "smile000000"

        self.validate_test_basics(
            _LOGGER,
            api,
            smile_version="3.0.15",
        )

        test_items = await self.device_test(api, "2022-05-16 00:00:01", testdata)
        assert api.gateway_id == "fe799307f1624099878210aa0b9f1475"
        assert self.entity_items == 491
        assert test_items == self.entity_items

        assert "af82e4ccf9c548528166d38e560662a4" in self.notifications
        await api.delete_notification()

        result = await self.tinker_thermostat(
            api, "c50f167537524366a5af7aa3942feb1e", good_schedules=[GF7_WOONKAMER]
        )
        assert result
        result = await self.tinker_thermostat(
            api, "82fa13f017d240daa0d0ea1775420f24", good_schedules=[CV_JESSIE]
        )
        assert result
        switch_change = await self.tinker_switch(
            api, "675416a629f343c495449970e2ca37b5"
        )
        assert not switch_change

        reboot = await self.tinker_reboot(api)
        assert reboot

        await api.close_connection()
        await self.disconnect(server, client)

        server, api, client = await self.connect_wrapper(raise_timeout=True)
        await self.device_test(api, "2022-05-16 00:00:01", testdata, skip_testing=True)
        result = await self.tinker_thermostat(
            api,
            "c50f167537524366a5af7aa3942feb1e",
            good_schedules=[GF7_WOONKAMER],
            unhappy=True,
        )
        assert result
        result = await self.tinker_thermostat(
            api,
            "82fa13f017d240daa0d0ea1775420f24",
            good_schedules=[CV_JESSIE],
            unhappy=True,
        )
        assert result

        tinkered = await self.tinker_actuator_temp(api, unhappy=True)
        assert not tinkered

        try:
            await api.delete_notification()
            notification_deletion = False  # pragma: no cover
        except pw_exceptions.ConnectionFailedError:
            notification_deletion = True
        assert notification_deletion

        reboot = await self.tinker_reboot(api, unhappy=True)
        assert reboot

        await api.close_connection()
        await self.disconnect(server, client)

    @pytest.mark.asyncio
    async def test_connect_adam_multiple_devices_per_zone(self):
        """Test an extensive setup of Adam with multiple devices per zone."""
        self.smile_setup = "adam_multiple_devices_per_zone"

        testdata = await self.load_testdata(SMILE_TYPE, self.smile_setup)
        server, api, client = await self.connect_wrapper()
        assert api.smile.hostname == "smile000000"

        self.validate_test_basics(
            _LOGGER,
            api,
            smile_version="3.0.15",
        )

        test_items = await self.device_test(api, "2022-05-16 00:00:01", testdata)
        assert self.entity_items == 499
        assert test_items == self.entity_items

        assert "af82e4ccf9c548528166d38e560662a4" in self.notifications

        result = await self.tinker_thermostat(
            api, "c50f167537524366a5af7aa3942feb1e", good_schedules=[GF7_WOONKAMER]
        )
        assert result
        result = await self.tinker_thermostat(
            api, "82fa13f017d240daa0d0ea1775420f24", good_schedules=[CV_JESSIE]
        )
        assert result
        switch_change = await self.tinker_switch(
            api, "675416a629f343c495449970e2ca37b5"
        )
        assert not switch_change
        # Test a blocked group-change, both relays are locked.
        group_change = await self.tinker_switch(
            api,
            "e8ef2a01ed3b4139a53bf749204fe6b4",
            ["02cf28bfec924855854c544690a609ef", "4a810418d5394b3f82727340b91ba740"],
        )
        assert not group_change

        await api.close_connection()
        await self.disconnect(server, client)

    @pytest.mark.asyncio
    async def test_adam_heatpump_cooling(self):
        """Test Adam with heatpump in cooling mode and idle."""
        self.smile_setup = "adam_heatpump_cooling"

        testdata = await self.load_testdata(SMILE_TYPE, self.smile_setup)
        server, api, client = await self.connect_wrapper()

        test_items = await self.device_test(api, "2022-01-02 00:00:01", testdata)
        assert self.entity_items == 780
        assert test_items == self.entity_items
        assert self.cooling_present
        assert self._cooling_enabled
        # A zone keeps one climate setpoint, its presets carry heating and cooling
        # pylint: disable-next=protected-access
        zone = api._smile_api.gw_entities["04b15f6e884448288f811d29fb7b1b30"]
        assert "setpoint" in zone["thermostat"]
        assert zone["home_preset_temperature"]["setpoint_low"] == 19.0
        assert zone["home_preset_temperature"]["setpoint_high"] == 22.0
        # 20e73585 has cooling_allowed false in the fixture
        # pylint: disable-next=protected-access
        no_cool = api._smile_api.gw_entities["20e735858f8146cead98b873177a4f99"]
        assert no_cool["home_preset_temperature"]["setpoint"] == 18.0
        assert "setpoint_high" not in no_cool["home_preset_temperature"]
        # Its stored cooling setpoint is a default, so it must not block a write
        await api.set_number(
            "20e735858f8146cead98b873177a4f99", "home_preset_temperature", 22.5
        )
        # pylint: disable-next=protected-access
        assert api._smile_api._presets("20e735858f8146cead98b873177a4f99")["home"] == [
            22.5,
            22.0,
        ]

        await api.close_connection()
        await self.disconnect(server, client)

    @pytest.mark.asyncio
    async def test_connect_adam_onoff_cooling_fake_firmware(self):
        """Test an Adam with a fake OnOff cooling device in cooling mode."""
        self.smile_setup = "adam_onoff_cooling_fake_firmware"

        testdata = await self.load_testdata(SMILE_TYPE, self.smile_setup)
        server, api, client = await self.connect_wrapper()
        assert api.smile.hostname == "smile000000"

        self.validate_test_basics(
            _LOGGER,
            api,
            smile_version=None,
        )

        test_items = await self.device_test(api, "2022-01-02 00:00:01", testdata)
        assert self.entity_items == 116
        assert test_items == self.entity_items
        assert self.cooling_present
        # assert self._cooling_enabled - no cooling_enabled indication present

        await api.close_connection()
        await self.disconnect(server, client)

    @pytest.mark.asyncio
    async def test_connect_adam_plus_anna(self):
        """Test Adam (firmware 3.0) with Anna setup."""
        self.smile_setup = "adam_plus_anna"

        testdata = await self.load_testdata(SMILE_TYPE, self.smile_setup)
        server, api, client = await self.connect_wrapper()
        assert api.smile.hostname == "smile000000"

        self.validate_test_basics(
            _LOGGER,
            api,
            smile_version="3.0.15",
        )

        test_items = await self.device_test(api, "2020-03-22 00:00:01", testdata)
        assert api.gateway_id == "b128b4bbbd1f47e9bf4d756e8fb5ee94"
        assert self.entity_items == 113
        assert test_items == self.entity_items
        assert "6fb89e35caeb4b1cb275184895202d84" in self.notifications

        result = await self.tinker_thermostat(
            api, "009490cc2f674ce6b576863fbb64f867", good_schedules=["Weekschema"]
        )
        assert result
        switch_change = await self.tinker_switch(
            api, "aa6b0002df0a46e1b1eb94beb61eddfe"
        )
        assert switch_change
        await api.close_connection()
        await self.disconnect(server, client)

        server, api, client = await self.connect_wrapper(raise_timeout=True)
        await self.device_test(api, "2020-03-22 00:00:01", testdata, skip_testing=True)
        result = await self.tinker_thermostat(
            api,
            "009490cc2f674ce6b576863fbb64f867",
            good_schedules=["Weekschema"],
            unhappy=True,
        )
        assert result
        switch_change = await self.tinker_switch(
            api, "aa6b0002df0a46e1b1eb94beb61eddfe", unhappy=True
        )
        assert switch_change
        await api.close_connection()
        await self.disconnect(server, client)

    @pytest.mark.asyncio
    async def test_adam_plus_jip(self):
        """Test Adam with Jip setup."""
        self.smile_setup = "adam_jip"

        testdata = await self.load_testdata(SMILE_TYPE, self.smile_setup)
        server, api, client = await self.connect_wrapper()

        test_items = await self.device_test(api, "2021-06-20 00:00:01", testdata)
        assert api.gateway_id == "b5c2386c6f6342669e50fe49dd05b188"
        assert self.entity_items == 366
        assert test_items == self.entity_items

        # Negative test
        result = await self.tinker_thermostat(
            api,
            "13228dab8ce04617af318a2888b3c548",
            schedule_on=False,
            good_schedules=[None],
        )
        assert result

        result = await self.tinker_thermostat_schedule(
            api,
            "13228dab8ce04617af318a2888b3c548",
            "off",
            good_schedules=[None],
        )
        assert result

        tinkered = await self.tinker_dhw_mode(
            api, "e4684553153b44afbef2200885f379dc", "dhw_mode", 2
        )
        assert not tinkered

        tinkered = await self.tinker_actuator_temp(api)
        assert not tinkered

        await api.close_connection()
        await self.disconnect(server, client)
