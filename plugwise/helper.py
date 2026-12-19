"""Use of this source code is governed by the MIT license found in the LICENSE file.

Plugwise Smile protocol helpers.
"""

from __future__ import annotations

from contextlib import suppress
import math
from typing import cast

from plugwise.common import SmileCommon
from plugwise.constants import (
    ACTIVE_ACTUATORS,
    ACTIVE_KEYS,
    ACTUATOR_CLASSES,
    ADAM,
    ALLOWED_ZONE_PROFILES,
    ANNA,
    ATTR_NAME,
    ATTR_UNIT_OF_MEASUREMENT,
    DATA,
    DEVICE_MEASUREMENTS,
    DOMAIN_OBJECTS,
    ENERGY_WATT_HOUR,
    GROUP_MEASUREMENTS,
    HEATER_CENTRAL_MEASUREMENTS,
    LOCATIONS,
    LOGGER,
    MODULE_LOCATOR,
    NONE,
    OFF,
    P1_MEASUREMENTS,
    POWER_WATT,
    RULE_LOCATOR,
    SCHEDULE_DAYS,
    SCHEDULE_NUMBERS,
    SCHEDULE_PERIOD,
    SCHEDULE_TAG,
    SENSORS,
    TEMP_CELSIUS,
    THERMO_MATCHING,
    THERMOSTAT_CLASSES,
    TOGGLES,
    UOM,
    ZONE_MEASUREMENTS,
    ActuatorData,
    ActuatorDataType,
    ActuatorType,
    GwEntityData,
    ScheduleData,
    ScheduleSlot,
    SensorType,
    ThermoLoc,
    ToggleNameType,
)
from plugwise.util import (
    check_model,
    collect_power_values,
    common_match_cases,
    count_data_items,
    format_measure,
    skip_obsolete_measurements,
)

from defusedxml import ElementTree as etree
from munch import Munch
from packaging import version


def extend_plug_device_class(appl: Munch, appliance: etree.Element) -> None:
    """Extend device_class name of Plugs (Plugwise and Aqara) - Pw-Beta Issue #739."""

    if (
        (search := appliance.find("description")) is not None
        and (description := search.text) is not None
        and ("ZigBee protocol" in description or "smart plug" in description)
    ):
        appl.pwclass = f"{appl.pwclass}_plug"


def search_actuator_functionalities(
    appliance: etree.Element, actuator: str
) -> etree.Element | None:
    """Helper-function for finding the relevant actuator xml-structure."""
    locator = f"./actuator_functionalities/{actuator}"
    if (search := appliance.find(locator)) is not None:
        return search

    return None


def _own_rule_ids(rules: dict[str, dict[str, str]], loc_id: str) -> list[str]:
    """Return the ids of the rules attached to loc_id."""
    return [rule_id for rule_id, data in rules.items() if data["location"] == loc_id]


def _slot_order(slot: ScheduleSlot) -> tuple[int, str]:
    """Return a sort key that orders slots by their start in the week, Monday first."""
    start = slot.get("start")
    if isinstance(start, str) and start[:2] in SCHEDULE_DAYS:
        return SCHEDULE_DAYS.index(start[:2]), start[3:]
    return len(SCHEDULE_DAYS), ""


def _slot_settings(then: etree.Element) -> ScheduleSlot:
    """Return the settings of one schedule slot, from its <then> element."""
    settings: ScheduleSlot = {}
    for key, value in then.attrib.items():
        settings[key] = value
        if key in SCHEDULE_NUMBERS:
            # One unusable slot value must not break the whole update
            with suppress(ValueError):
                number = float(value)
                if math.isfinite(number):
                    settings[key] = number

    return settings


def _schedule_slot(when: etree.Element) -> ScheduleSlot:
    """Return one time slot of a schedule, from its <when> element."""
    slot: ScheduleSlot = {}
    for key, value in when.attrib.items():
        # The time attribute is a week interval such as "[mo 07:15,mo 16:30)"
        if key == "time" and (period := SCHEDULE_PERIOD.fullmatch(value)):
            slot["start"], slot["end"] = period.groups()
        else:
            slot[key] = value
    if (then := when.find("then")) is not None:
        slot.update(_slot_settings(then))

    return slot


class SmileHelper(SmileCommon):
    """The SmileHelper class."""

    def __init__(self) -> None:
        """Set the constructor for this class."""
        super().__init__()
        self._endpoint: str
        self._elga: bool
        self._dhw_allowed_modes: list[str] | None = None
        self._is_thermostat: bool
        self._loc_data: dict[str, ThermoLoc]
        self._schedule_old_states: dict[str, dict[str, str]]
        self._gateway_id: str = NONE
        self._zones: dict[str, GwEntityData]
        self.gw_entities: dict[str, GwEntityData]
        self.smile: Munch = Munch()

    @property
    def gateway_id(self) -> str:
        """Return the gateway-id."""
        return self._gateway_id

    @property
    def item_count(self) -> int:
        """Return the item-count."""
        return self._count

    def _get_appliances(self) -> None:
        """Collect all appliances with relevant info.

        Also, collect the P1 smartmeter info from a location
        as this one is not available as an appliance.
        """
        self._count = 0
        self._heater_id = NONE  # re-selected on every scan, avoid a stale id
        self._get_locations()

        for appliance in self._domain_objects.findall("./appliance"):
            appl = Munch()
            appl.available = None
            appl.entity_id = appliance.get("id")
            appl.firmware = None
            appl.hardware = None
            appl.location = None
            appl.mac = None
            appl.model = None
            appl.model_id = None
            appl.module_id = None
            appl.name = appliance.find("name").text
            appl.pwclass = appliance.find("type").text
            appl.wifi_mac_address = None
            appl.zigbee_mac = None
            appl.vendor_name = None

            # Don't collect data for the OpenThermGateway appliance, skip thermostat(s)
            # without actuator_functionalities, should be an orphaned device(s) (Core #81712)
            if appl.pwclass == "open_therm_gateway" or (
                appl.pwclass == "thermostat"
                and appliance.find("actuator_functionalities/") is None
            ):
                continue

            if (appl_loc := appliance.find("location")) is not None:
                appl.location = appl_loc.get("id")
            # Set location to the _home_loc_id when the appliance-location is not found,
            # except for thermostat-devices without a location, they are not active
            elif appl.pwclass not in THERMOSTAT_CLASSES:
                appl.location = self._home_loc_id

            # Don't show orphaned (no location) thermostat-types
            if appl.pwclass in THERMOSTAT_CLASSES and appl.location is None:
                continue

            extend_plug_device_class(appl, appliance)

            # Collect appliance info, skip orphaned/removed devices
            if not (appl := self._appliance_info_finder(appl, appliance)):
                continue

            self._create_gw_entities(appl)

        # A smartmeter is not present as an appliance, add it specifically
        if self.smile.type == "power" or self.smile.anna_p1:
            self._get_p1_smartmeter_info()

        # Sort the gw_entities
        self._reorder_devices()

    def _get_p1_smartmeter_info(self) -> None:
        """For P1 collect the connected SmartMeter info from the Home/building location.

        Note: For P1, the entity_id for the gateway and smartmeter are switched to maintain
        backward compatibility. For Anna P1, the smartmeter uses the home location_id directly.
        """
        appl = Munch()
        locator = MODULE_LOCATOR
        tag = "electricity"
        module_data = self._get_module_data(self._home_location, locator, key=tag)
        # No module-data present means the device has been removed
        if not module_data["contents"]:  # pragma: no cover
            return

        appl.available = None
        appl.entity_id = self._home_loc_id
        if not self.smile.anna_p1:
            appl.entity_id = self._gateway_id
        appl.firmware = module_data["firmware_version"]
        appl.hardware = module_data["hardware_version"]
        appl.location = self._home_loc_id
        appl.mac = None
        appl.model = module_data["vendor_model"]
        appl.model_id = None  # don't use model_id for SmartMeter
        appl.name = "P1"
        appl.pwclass = "smartmeter"
        appl.vendor_name = module_data["vendor_name"]
        appl.wifi_mac_address = None
        appl.zigbee_mac = None

        # Replace the entity_id of the gateway by the smartmeter location_id
        if not self.smile.anna_p1:
            self.gw_entities[self._home_loc_id] = self.gw_entities.pop(self._gateway_id)
            self._gateway_id = self._home_loc_id

        self._create_gw_entities(appl)

    def _get_locations(self) -> None:
        """Collect all locations."""
        counter = 0
        loc = Munch()
        locations = self._domain_objects.findall("./location")
        if not locations:
            raise KeyError("No location data present!")

        for location in locations:
            loc.loc_id = location.get("id")
            loc.name = location.find("name").text
            loc._type = location.find("type").text
            self._loc_data[loc.loc_id] = {"name": loc.name}
            # Home location is of type building
            if loc._type == "building":
                counter += 1
                self._home_loc_id = loc.loc_id
                self._home_location = self._domain_objects.find(
                    f"./location[@id='{loc.loc_id}']"
                )

        if counter == 0:
            raise KeyError(
                "Error, location Home (building) not found!"
            )  # pragma: no cover

    def _appliance_info_finder(self, appl: Munch, appliance: etree.Element) -> Munch:
        """Collect info for all appliances found."""
        match appl.pwclass:
            case "gateway":
                # Collect gateway entity info
                return self._appl_gateway_info(appl, appliance)
            case _ as dev_class if dev_class in THERMOSTAT_CLASSES:
                # Collect thermostat entity info
                return self._appl_thermostat_info(appl, appliance)
            case "heater_central":
                # Collect heater_central entity info
                # Skips orphaned heater_centrals (Core Issues #104433, #199046)
                if not (
                    appl := self._appl_heater_central_info(appl, appliance, False)
                ):  # False means non-legacy entity
                    return Munch()
                self._collect_dhw_modes(appliance)

                return appl
            case _ as s if s.endswith("_plug"):
                # Collect info from plug-types (Plug, Aqara Smart Plug)
                locator = MODULE_LOCATOR
                module_data = self._get_module_data(appliance, locator)
                # A plug without module-data is orphaned/ no present
                if not module_data["contents"]:
                    return Munch()

                appl.available = module_data["reachable"]
                appl.firmware = module_data["firmware_version"]
                appl.hardware = module_data["hardware_version"]
                appl.model_id = module_data["vendor_model"]
                appl.vendor_name = module_data["vendor_name"]
                appl.model = check_model(appl.model_id, appl.vendor_name)
                appl.zigbee_mac = module_data["zigbee_mac_address"]
                return appl
            case _:  # pragma: no cover
                return Munch()

    def _collect_dhw_modes(self, appliance: etree.Element) -> None:
        """Collect the DHW modes."""
        # Collect the Loria dhw modes
        self._dhw_allowed_modes = self._get_appl_actuator_modes(
            appliance, "domestic_hot_water_mode_control_functionality"
        )
        # Determine the dhw modes from the domestic_hot_water_comfort_mode toggle
        if self._dhw_allowed_modes:
            return

        self._get_toggle_state(
            appliance, "domestic_hot_water_comfort_mode", "dhw_cm_switch", {}
        )

    def _appl_gateway_info(self, appl: Munch, appliance: etree.Element) -> Munch:
        """Helper-function for _appliance_info_finder()."""
        self._gateway_id = appl.entity_id
        locator = "./gateway/firmware_version"
        appl.firmware = self._domain_objects.find(locator).text
        appl.hardware = self.smile.hw_version
        appl.mac = self.smile.mac_address
        appl.model = self.smile.model
        appl.model_id = self.smile.model_id
        appl.name = self.smile.name
        appl.vendor_name = "Plugwise"
        appl.wifi_mac_address = self.smile.wifi_mac_address

        # Adam: collect the ZigBee MAC address of the Smile
        if self.check_name(ADAM):
            if (
                found := self._domain_objects.find(".//protocols/zig_bee_coordinator")
            ) is not None:
                appl.zigbee_mac = found.find("mac_address").text

            # Also, collect regulation_modes and check for cooling, indicating cooling-mode is present
            self._reg_allowed_modes = self._get_appl_actuator_modes(
                appliance, "regulation_mode_control_functionality"
            )

            # Finally, collect the gateway_modes
            self._gw_allowed_modes = []
            locator = "./actuator_functionalities/gateway_mode_control_functionality[type='gateway_mode']/allowed_modes"
            if appliance.find(locator) is not None:
                # Limit the possible gateway-modes
                self._gw_allowed_modes = ["away", "full", "vacation"]

        return appl

    def _get_appl_actuator_modes(
        self, appliance: etree.Element, actuator_type: str
    ) -> list[str]:
        """Get allowed modes for the given actuator type."""
        mode_list: list[str] = []
        if (
            search := search_actuator_functionalities(appliance, actuator_type)
        ) is not None and (modes := search.find("allowed_modes")) is not None:
            for mode in modes:
                mode_list.append(mode.text)

        return mode_list

    def _get_zone_data(self, loc_id: str, zone: GwEntityData) -> None:
        """Helper-function for smile.py: _get_entity_data().

        Collect the location/zone-data based on location id.
        """
        data: GwEntityData = {"sensors": {}}
        measurements = ZONE_MEASUREMENTS
        if (
            location := self._domain_objects.find(f'./location[@id="{loc_id}"]')
        ) is not None:
            self._appliance_measurements(location, data, measurements)
            self._get_actuator_functionalities(location, zone, data)

        zone.update(data)

    def _get_measurement_data(self, entity_id: str, entity: GwEntityData) -> None:
        """Helper-function for smile.py: _get_entity_data().

        Collect the appliance-data based on entity_id.
        """
        data: GwEntityData = {"binary_sensors": {}, "sensors": {}, "switches": {}}

        # Get P1 smartmeter data from LOCATIONS
        is_smartmeter = entity.get("dev_class") == "smartmeter"
        smile_is_power = self.smile.type == "power"
        if is_smartmeter and (smile_is_power or self.smile.anna_p1):
            data.update(self._power_data_from_location())

        if smile_is_power and not self.smile.anna_p1:
            entity.update(data)
            return

        # Get group data
        if "members" in entity:
            self._collect_group_sensors(data, entity_id, GROUP_MEASUREMENTS)

        # Get non-P1 data from APPLIANCES
        measurements = DEVICE_MEASUREMENTS
        if self._is_thermostat and entity_id == self.heater_id:
            measurements = HEATER_CENTRAL_MEASUREMENTS
            # Show the available dhw_modes
            if self._dhw_allowed_modes:
                data["dhw_modes"] = self._dhw_allowed_modes
                # Counting of this item is done in _appliance_measurements()

        if (
            appliance := self._collect_appliance_data(
                data, entity, entity_id, measurements
            )
        ) is not None:
            self._get_regulation_mode(appliance, entity_id, data)
            self._get_gateway_mode(appliance, entity_id, data)
            self._get_gateway_outdoor_temp(entity_id, data)

        if "c_heating_state" in data:
            self._process_c_heating_state(data)
            # Remove c_heating_state after processing
            data.pop("c_heating_state")
            self._count -= 1

        if self._is_thermostat and self.check_name(ANNA):
            self._update_anna_cooling(entity_id, data)

        self._cleanup_data(data)

        entity.update(data)

    def _collect_group_sensors(
        self,
        data: GwEntityData,
        group_id: str,
        measurements: dict[str, UOM],
    ) -> None:
        """Collect group sensors."""
        if (
            group := self._domain_objects.find(f'./group[@id="{group_id}"]')
        ) is not None:
            for measurement, attrs in measurements.items():
                locator = f'.//logs/point_log[type="{measurement}"]/period/measurement'
                if (group_meas_loc := group.find(locator)) is None:
                    continue

                common_match_cases(measurement, attrs, group_meas_loc, data)
                self._count += 1

    def _collect_appliance_data(
        self,
        data: GwEntityData,
        entity: GwEntityData,
        entity_id: str,
        measurements: dict[str, DATA | UOM],
    ) -> etree.Element | None:
        """Collect initial appliance data."""
        if (
            appliance := self._domain_objects.find(f'./appliance[@id="{entity_id}"]')
        ) is not None:
            # Collect the cooling enabled toggle state
            self._appliance_measurements(appliance, data, measurements)
            self._get_lock_state(appliance, data)

            for toggle, name in TOGGLES.items():
                self._get_toggle_state(appliance, toggle, name, data)

            if appliance.find("type").text in ACTUATOR_CLASSES:
                self._get_actuator_functionalities(appliance, entity, data)

            return appliance

        return None

    def _power_data_from_location(self) -> GwEntityData:
        """Helper-function for smile.py: _get_entity_data().

        Collect the power-data from the Home location.
        """
        data: GwEntityData = {"sensors": {}}
        loc = Munch()
        log_list: list[str] = ["point_log", "cumulative_log", "interval_log"]
        t_string = "tariff"

        loc.logs = self._home_location.find("./logs")
        for loc.measurement, loc.attrs in P1_MEASUREMENTS.items():
            for loc.log_type in log_list:
                collect_power_values(data, loc, t_string)

        self._count += len(data["sensors"])
        return data

    def _appliance_measurements(
        self,
        appliance: etree.Element,
        data: GwEntityData,
        measurements: dict[str, DATA | UOM],
    ) -> None:
        """Helper-function for _get_measurement_data() - collect appliance measurement data."""
        for measurement, attrs in measurements.items():
            p_locator = f'.//logs/point_log[type="{measurement}"]/period/measurement'
            if (appl_p_loc := appliance.find(p_locator)) is not None:
                if skip_obsolete_measurements(appliance, measurement):
                    continue

                old_measurement = measurement
                if new_name := getattr(attrs, ATTR_NAME, None):
                    measurement = new_name

                match measurement:
                    case "elga_status_code":
                        data["elga_status_code"] = int(appl_p_loc.text)
                    case "select_dhw_mode":
                        self._select_dhw_mode(appl_p_loc.text, data, old_measurement)

                common_match_cases(measurement, attrs, appl_p_loc, data)

            # Only power-measurements have a matching energy interval_log, skip the others
            if getattr(attrs, ATTR_UNIT_OF_MEASUREMENT) != POWER_WATT:
                continue

            i_locator = f'.//logs/interval_log[type="{measurement}"]/period/measurement'
            if (appl_i_loc := appliance.find(i_locator)) is not None:
                name = cast(SensorType, f"{measurement}_interval")
                data["sensors"][name] = format_measure(
                    appl_i_loc.text, ENERGY_WATT_HOUR
                )

        if measurements is HEATER_CENTRAL_MEASUREMENTS:
            self._appliance_cumulative_measurements(appliance, data, measurements)

        self._count = count_data_items(self._count, data)

    def _appliance_cumulative_measurements(
        self,
        appliance: etree.Element,
        data: GwEntityData,
        measurements: dict[str, DATA | UOM],
    ) -> None:
        """Helper-function for _appliance_measurements() - collect cumulative_log measurement data.

        Only for the heater_central: counters like burner-starts and operation-times.
        Only sensor-keys are collected and a value already collected from a point_log
        is never overwritten.
        """
        for measurement, attrs in measurements.items():
            name = cast(SensorType, getattr(attrs, ATTR_NAME, None) or measurement)
            if name not in SENSORS or name in data["sensors"]:
                continue

            locator = f'.//logs/cumulative_log[type="{measurement}"]/period/measurement'
            if (appl_c_loc := appliance.find(locator)) is None:
                continue

            data["sensors"][name] = format_measure(
                appl_c_loc.text, getattr(attrs, ATTR_UNIT_OF_MEASUREMENT)
            )

    def _select_dhw_mode(self, text: str, data: GwEntityData, measurement: str) -> None:
        """Set the selected dhw mode."""
        if self._dhw_allowed_modes and "select_dhw_mode" not in data:
            data["select_dhw_mode"] = text
            if measurement == "domestic_hot_water_comfort_mode":
                data["select_dhw_mode"] = "comfort" if text == "on" else "eco"

    def _get_toggle_state(
        self,
        xml: etree.Element,
        toggle: str,
        name: ToggleNameType,
        data: GwEntityData,
    ) -> None:
        """Helper-function for _get_measurement_data().

        Obtain the toggle state of a 'toggle' = switch.
        """
        if xml.find("type").text == "heater_central":
            locator = f"./actuator_functionalities/toggle_functionality[type='{toggle}']/state"
            if (state := xml.find(locator)) is not None:
                if "switches" in data:
                    data["switches"][name] = state.text == "on"
                    self._count += 1
                if (
                    not self._dhw_allowed_modes
                    and toggle == "domestic_hot_water_comfort_mode"
                ):
                    self._dhw_allowed_modes = ["comfort", "eco"]

    def _get_plugwise_notifications(self) -> None:
        """Collect the Plugwise notifications."""
        self._notifications = {}
        for notification in self._domain_objects.findall("./notification"):
            try:
                msg_id = notification.get("id")
                msg_type = notification.find("type").text
                msg = notification.find("message").text
                self._notifications[msg_id] = {msg_type: msg}
                LOGGER.debug("Plugwise notifications: %s", self._notifications)
            except AttributeError:  # pragma: no cover
                LOGGER.debug(
                    "Plugwise notification present but unable to process, manually investigate: %s",
                    f"{self._endpoint}{DOMAIN_OBJECTS}",
                )

    def _get_actuator_functionalities(
        self, xml: etree.Element, entity: GwEntityData, data: GwEntityData
    ) -> None:
        """Get and process the actuator_functionalities details for an entity.

        Add the resulting dict(s) to the entity's data.
        """
        for item in ACTIVE_ACTUATORS:
            # Skip max_dhw_temperature, not initially valid,
            # skip thermostat for all but zones with thermostats
            if item == "max_dhw_temperature" or (
                item == "thermostat"
                and (
                    entity["dev_class"] != "climate"
                    if self.check_name(ADAM)
                    else entity["dev_class"] != "thermostat"
                )
            ):
                continue

            temp_dict: ActuatorData = {}
            functionality = "thermostat_functionality"
            if item == "temperature_offset":
                functionality = "offset_functionality"
            # When there is no updated_date-text, skip the actuator
            updated_date_location = f'.//actuator_functionalities/{functionality}[type="{item}"]/updated_date'
            if (
                updated_date_key := xml.find(updated_date_location)
            ) is not None and updated_date_key.text is None:
                continue

            for key in ACTIVE_KEYS:
                locator = (
                    f'.//actuator_functionalities/{functionality}[type="{item}"]/{key}'
                )
                if (pw_function := xml.find(locator)) is not None:
                    if key == "offset":
                        # Add limits and resolution for temperature_offset,
                        # not provided by Plugwise in the XML data
                        temp_dict["lower_bound"] = -2.0
                        temp_dict["resolution"] = 0.1
                        temp_dict["upper_bound"] = 2.0
                        self._count += 3
                        # Rename offset to setpoint
                        key = "setpoint"

                    act_key = cast(ActuatorDataType, key)
                    self._count += 1
                    try:
                        temp_dict[act_key] = format_measure(
                            pw_function.text, TEMP_CELSIUS
                        )
                    except ValueError:
                        temp_dict[act_key] = str(pw_function.text)

            if temp_dict:
                item, temp_dict = self._create_special_dicts(item, data, temp_dict)
                act_item = cast(ActuatorType, item)
                data[act_item] = temp_dict

    def _get_actuator_mode(
        self, appliance: etree.Element, entity_id: str, key: str
    ) -> str | None:
        """Helper-function for _get_regulation_mode and _get_gateway_mode.

        Collect the requested gateway mode.
        """
        if not (entity_id == self._gateway_id and self.check_name(ADAM)):
            return None

        if (search := search_actuator_functionalities(appliance, key)) is not None:
            return str(search.find("mode").text)

        return None

    def _get_regulation_mode(
        self, appliance: etree.Element, entity_id: str, data: GwEntityData
    ) -> None:
        """Helper-function for _get_measurement_data().

        Adam gateway: collect the gateway regulation_mode.
        """
        if (
            mode := self._get_actuator_mode(
                appliance, entity_id, "regulation_mode_control_functionality"
            )
        ) is not None:
            # Below line needs to be here to set the boolean for both older and recent Adam firmware versions
            self._cooling_enabled = mode == "cooling"
            if self._reg_allowed_modes:
                data["select_regulation_mode"] = mode
                self._count += 1

    def _get_gateway_mode(
        self, appliance: etree.Element, entity_id: str, data: GwEntityData
    ) -> None:
        """Helper-function for _get_measurement_data().

        Adam gateway: collect the gateway mode.
        """
        if (
            mode := self._get_actuator_mode(
                appliance, entity_id, "gateway_mode_control_functionality"
            )
        ) is not None and self._gw_allowed_modes:
            data["select_gateway_mode"] = mode
            self._count += 1

    def _get_gateway_outdoor_temp(self, entity_id: str, data: GwEntityData) -> None:
        """Adam & Anna: the Smile outdoor_temperature is present in the Home location."""
        if self._is_thermostat and entity_id == self._gateway_id:
            locator = "./logs/point_log[type='outdoor_temperature']/period/measurement"
            if (found := self._home_location.find(locator)) is not None:
                value = format_measure(found.text, NONE)
                data.update({"sensors": {"outdoor_temperature": value}})
                self._count += 1

    def _process_c_heating_state(self, data: GwEntityData) -> None:
        """Helper-function for _get_measurement_data().

        Process the central_heating_state value.
        """
        # Adam or Anna + OnOff device
        if self._on_off_device:
            self._process_on_off_device_c_heating_state(data)

        # Anna + Elga: use central_heating_state to show heating_state
        if self._elga:
            data["binary_sensors"]["heating_state"] = data["c_heating_state"]

    def _process_on_off_device_c_heating_state(self, data: GwEntityData) -> None:
        """Adam or Anna + OnOff device - use central_heating_state to show heating/cooling_state.

        Solution for Core issue #81839.
        """
        if self.check_name(ANNA):
            data["binary_sensors"]["heating_state"] = data["c_heating_state"]

        if self.check_name(ADAM):
            # First count when not present, then create and init to False.
            # When present init to False
            if "heating_state" not in data["binary_sensors"]:
                self._count += 1
            data["binary_sensors"]["heating_state"] = False

            if "cooling_state" not in data["binary_sensors"]:
                self._count += 1
            data["binary_sensors"]["cooling_state"] = False

            if self._cooling_enabled:
                data["binary_sensors"]["cooling_state"] = data["c_heating_state"]
            else:
                data["binary_sensors"]["heating_state"] = data["c_heating_state"]

    def _update_anna_cooling(self, entity_id: str, data: GwEntityData) -> None:
        """Update the Anna heater_central entity for cooling.

        Support added for Techneco Elga and Thercon Loria/Thermastage.
        """
        if entity_id != self.heater_id:
            return

        if "elga_status_code" in data:
            self._update_elga_cooling(data)
        elif self._cooling_present and "cooling_state" in data["binary_sensors"]:
            self._update_loria_cooling(data)

    def _update_elga_cooling(self, data: GwEntityData) -> None:
        """# Anna+Elga: base cooling_state on the elga-status-code.

        For Elga, 'elga_status_code' in (8, 9) means cooling is enabled.
        'elga_status_code' = 8 means cooling is active, 9 means idle.
        """
        if data["thermostat_supports_cooling"]:
            # Techneco Elga has cooling-capability
            self._cooling_present = True
            data["model"] = "Generic heater/cooler"
            # Cooling_enabled in xml does NOT show the correct status!
            # Setting it specifically:
            self._cooling_enabled = data["binary_sensors"]["cooling_enabled"] = data[
                "elga_status_code"
            ] in (8, 9)
            data["binary_sensors"]["cooling_state"] = self._cooling_active = (
                data["elga_status_code"] == 8
            )
            # Elga has no cooling-switch
            if "cooling_ena_switch" in data["switches"]:
                data["switches"].pop("cooling_ena_switch")
                self._count -= 1

        data.pop("elga_status_code", None)
        self._count -= 1

    def _update_loria_cooling(self, data: GwEntityData) -> None:
        """Loria/Thermastage: base cooling-related on cooling_state and modulation_level.

        For the Loria or Thermastage heatpump connected to an Anna cooling-enabled is
        indicated via the Cooling Enable switch in the Plugwise App.
        """
        # For Loria/Thermastage it's not clear if cooling_enabled in xml shows the correct status,
        # setting it specifically:
        self._cooling_enabled = data["binary_sensors"]["cooling_enabled"] = data[
            "binary_sensors"
        ]["cooling_state"]
        self._cooling_active = data["sensors"]["modulation_level"] == 100
        # For Loria the above does not work (pw-beta issue #301)
        if "cooling_ena_switch" in data["switches"]:
            self._cooling_enabled = data["binary_sensors"]["cooling_enabled"] = data[
                "switches"
            ]["cooling_ena_switch"]
            self._cooling_active = data["binary_sensors"]["cooling_state"]

    def _cleanup_data(self, data: GwEntityData) -> None:
        """Helper-function for _get_measurement_data().

        Clean up the data dict.
        """
        # Don't show cooling-related when no cooling present,
        # but, keep cooling_enabled for Elga
        if not self._cooling_present:
            if "cooling_state" in data["binary_sensors"]:
                data["binary_sensors"].pop("cooling_state")
                self._count -= 1
            if "cooling_ena_switch" in data["switches"]:
                data["switches"].pop("cooling_ena_switch")  # pragma: no cover
                self._count -= 1  # pragma: no cover
            if "cooling_enabled" in data["binary_sensors"]:
                data["binary_sensors"].pop("cooling_enabled")  # pragma: no cover
                self._count -= 1  # pragma: no cover

        if "thermostat_supports_cooling" in data:
            data.pop("thermostat_supports_cooling", None)
            self._count -= 1

    def _scan_thermostats(self) -> None:
        """Helper-function for smile.py: get_all_entities().

        Adam only: update locations with thermostat ranking results and use
        the result to update the device_class of secondary thermostats.
        """
        if not self.check_name(ADAM):
            return

        self._match_and_rank_thermostats()
        for location_id, location in self._loc_data.items():
            if location["primary_prio"] != 0:
                self._zones[location_id] = {
                    "dev_class": "climate",
                    "model": "ThermoZone",
                    "name": location["name"],
                    "thermostats": {
                        "primary": location["primary"],
                        "secondary": location["secondary"],
                    },
                    "vendor": "Plugwise",
                }
                self._count += 5

    def _match_and_rank_thermostats(self) -> None:
        """Helper-function for _scan_thermostats().

        Match thermostat-appliances with locations, rank them for locations with multiple thermostats.
        """
        for location_id, location in self._loc_data.items():
            location.update({"primary": [], "primary_prio": 0, "secondary": []})
            for entity_id, entity in self.gw_entities.items():
                self._rank_thermostat(
                    entity_id, entity, location_id, location, THERMO_MATCHING
                )

    def _rank_thermostat(
        self,
        entity_id: str,
        entity: GwEntityData,
        location_id: str,
        location: ThermoLoc,
        thermo_matching: dict[str, int],
    ) -> None:
        """Helper-function for _scan_thermostats().

        Rank the thermostat based on entity-thermostat-type: primary or secondary.
        There can be several primary and secondary thermostats per location.
        """
        if not (
            "location" in entity
            and location_id == entity["location"]
            and (appl_class := entity["dev_class"]) in thermo_matching
        ):
            return None

        # Pre-elect new primary
        if thermo_matching[appl_class] == location["primary_prio"]:
            location["primary"].append(entity_id)
        elif (thermo_rank := thermo_matching[appl_class]) > location["primary_prio"]:
            location["primary_prio"] = thermo_rank
            # Demote former primary
            if tl_primary := location["primary"]:
                location["secondary"] += tl_primary
                location["primary"] = []
            # Crown primary
            location["primary"].append(entity_id)
        else:
            location["secondary"].append(entity_id)

    def _control_state(self, data: GwEntityData) -> str | bool:
        """Helper-function for _get_location_data().

        Adam: collect the thermostat control_state of a location.
        Represents the heating/cooling demand-state of the local primary thermostat.
        Note: heating or cooling can still be active when the setpoint has been reached.
        """
        if (thermostat := data.get("thermostat")) is None:
            return False

        if (ctrl_state := thermostat.get("control_state")) is not None:
            data["thermostat"].pop("control_state")
            self._count -= 1
            return ctrl_state

        # Handle missing control_state in regulation_mode off for firmware >= 3.2.0 (issue #776)
        # In newer firmware versions, default to "off" when control_state is not present
        if self.smile.version != version.Version("0.0.0"):
            if self.smile.version >= version.parse("3.2.0"):
                return "off"

            # Older Adam firmware does not have the control_state xml-key
            # Work around this by comparing the reported temperature and setpoint for a location
            setpoint = data["thermostat"]["setpoint"]
            temperature = data["thermostat"]["current"]
            # No cooling available in older firmware
            return "heating" if temperature < setpoint else "off"

        return False  # pragma: no cover

    def _heating_valves(self) -> int | bool:
        """Helper-function for smile.py: _get_adam_data().

        Collect amount of open valves indicating active direct heating.
        For cases where the heat is provided from an external shared source (city heating).
        """
        loc_found: int = 0
        open_valve_count: int = 0
        for appliance in self._domain_objects.findall("./appliance"):
            locator = './logs/point_log[type="valve_position"]/period/measurement'
            if (appl_loc := appliance.find(locator)) is not None:
                loc_found += 1
                if float(appl_loc.text) > 0.0:
                    open_valve_count += 1

        return False if loc_found == 0 else open_valve_count

    def _regulation_control(self, data: GwEntityData) -> None:
        """Helper-function for smile.py: _get_location_data().

        Adam: collect the thermostat regulation_control state of a location.
        """
        if (thermostat := data.get("thermostat")) is None:
            LOGGER.warning(
                "Thermostat data in Zone %s is incomplete. Check the Zone configuration in the Plugwise App.",
                data.get("name"),
            )
            return

        if (reg_control := thermostat.get("regulation_control")) is not None:
            data["select_zone_profile"] = reg_control
            data["zone_profiles"] = ALLOWED_ZONE_PROFILES
            data["thermostat"].pop("regulation_control")
            self._count += 1  # Add 2, remove 1

    def _preset(self, loc_id: str) -> str | None:
        """Helper-function for smile.py: device_data_climate().

        Collect the active preset based on Location ID.
        """
        locator = f'./location[@id="{loc_id}"]/preset'
        if (preset := self._domain_objects.find(locator)) is not None:
            return str(preset.text)

        return None  # pragma: no cover

    def _cooling_allowed(self, loc_id: str) -> bool:
        """Helper-function for data.py: _climate_data() and smile.py: set_preset_temperature().

        Collect whether cooling is allowed in a zone, based on Location ID.
        Assume it is where the zone says nothing, leaving the gateway-wide
        capability to decide.
        """
        locator = (
            f'./location[@id="{loc_id}"]/actuator_functionalities'
            "/thermostat_functionality/cooling_allowed"
        )
        if (allowed := self._domain_objects.find(locator)) is not None:
            return str(allowed.text) == "true"

        return True

    def _presets(self, loc_id: str) -> dict[str, list[float]]:
        """Collect Presets for a Thermostat based on location_id."""
        presets: dict[str, list[float]] = {}
        if not (rule_ids := self._preset_rule_ids(loc_id)):
            return presets  # pragma: no cover

        for rule_id in rule_ids:
            directives = self._domain_objects.find(f'rule[@id="{rule_id}"]/directives')
            for directive in directives:
                preset = directive.find("then").attrib
                presets[directive.get("preset")] = [
                    float(preset["heating_setpoint"]),
                    float(preset["cooling_setpoint"]),
                ]

        return presets

    def _preset_rule_ids(self, loc_id: str) -> list[str]:
        """Helper-function for _presets().

        Read only the preset rule attached to loc_id, so each zone gets its own presets.
        Fall back to all preset rules when none or several are attached.
        """
        if (rule_id := self._preset_rule_id(loc_id)) is not None:
            return [rule_id]

        return list(self._all_preset_rules(loc_id))

    def _preset_rule_id(self, loc_id: str) -> str | None:
        """Return the id of the one preset rule attached to loc_id, or None."""
        own = _own_rule_ids(self._all_preset_rules(loc_id), loc_id)
        return own[0] if len(own) == 1 else None

    def _all_preset_rules(self, loc_id: str) -> dict[str, dict[str, str]]:
        """Collect all preset rules, choosing tagged or named rules per zone.

        Use the rules found by name when loc_id has no tagged rule of its own but does
        have a rule by name, or when there are no tagged rules at all.
        """
        tag_1 = "zone_setpoint_and_state_based_on_preset"
        tag_2 = "Thermostat presets"
        tagged = self._rule_ids_by_tag(tag_1, loc_id)
        if _own_rule_ids(tagged, loc_id):
            return tagged

        named = self._rule_ids_by_name(tag_2, loc_id)
        if _own_rule_ids(named, loc_id) or not tagged:
            return named

        return tagged

    def _rule_ids_by_name(self, name: str, loc_id: str) -> dict[str, dict[str, str]]:
        """Helper-function for _presets().

        Obtain the rule_id from the given name and and provide the location_id, when present.
        """
        schedule_ids: dict[str, dict[str, str]] = {}
        locator = f'./contexts/context/zone/location[@id="{loc_id}"]'
        for rule in self._domain_objects.findall(RULE_LOCATOR):
            # Comparing here keeps a name holding a quote out of the XPath
            if rule.findtext("name") != name:
                continue
            if rule.find(locator) is not None:
                schedule_ids[rule.get("id")] = {
                    "location": loc_id,
                    "name": name,
                }
            else:
                schedule_ids[rule.get("id")] = {
                    "location": NONE,
                    "name": name,
                }

        return schedule_ids

    def _rule_ids_by_tag(self, tag: str, loc_id: str) -> dict[str, dict[str, str]]:
        """Helper-function for _presets() and _schedules().

        Obtain the rule_id from the given template_tag and provide the location_id, when present.
        """
        schedule_ids: dict[str, dict[str, str]] = {}
        locator1 = f'./template[@tag="{tag}"]'
        locator2 = f'./contexts/context/zone/location[@id="{loc_id}"]'
        for rule in self._domain_objects.findall(RULE_LOCATOR):
            if rule.find(locator1) is not None:
                name = rule.find("name").text
                if rule.find(locator2) is not None:
                    schedule_ids[rule.get("id")] = {
                        "location": loc_id,
                        "name": name,
                    }
                else:
                    schedule_ids[rule.get("id")] = {
                        "location": NONE,
                        "name": name,
                    }

        return schedule_ids

    def _schedules(self, location: str) -> tuple[list[str], str]:
        """Helper-function for smile.py: _climate_data().

        Obtain the available schedules/schedules. Adam: a schedule can be connected to more than one location.
        NEW: when a location_id is present then the schedule is active. Valid for both Adam and non-legacy Anna.
        """
        available: list[str] = [OFF]
        rule_ids: dict[str, dict[str, str]] = {}
        selected = OFF
        tag = SCHEDULE_TAG
        if not (rule_ids := self._rule_ids_by_tag(tag, location)):
            return available, selected

        schedules: list[str] = []
        for rule_id, data in rule_ids.items():
            name = data["name"]
            locator = f'{RULE_LOCATOR}[@id="{rule_id}"]/directives'
            # Show an empty schedule as no schedule found
            if self._domain_objects.find(locator) is None:
                continue  # pragma: no cover

            available.append(name)
            if location == data["location"]:
                selected = name
            schedules.append(name)

        return available, selected

    def _schedule_rules(self) -> dict[str, ScheduleData]:
        """Helper-function for data.py: _update_gw_entities().

        Collect every weekly schedule on the gateway, keyed by rule id.
        """
        schedules: dict[str, ScheduleData] = {}
        locator = f'./template[@tag="{SCHEDULE_TAG}"]'
        for rule in self._domain_objects.findall(RULE_LOCATOR):
            if rule.find(locator) is None or rule.find("directives") is None:
                continue

            slots = [_schedule_slot(when) for when in rule.findall("directives/when")]
            schedules[rule.get("id")] = {
                "name": rule.findtext("name", ""),
                "active": rule.findtext("active") == "true",
                "zones": [
                    location.get("id")
                    for location in rule.findall("contexts/context/zone/location")
                ],
                "slots": sorted(slots, key=_slot_order),
            }

        return schedules

    def _thermostat_uri(self, loc_id: str) -> str:
        """Helper-function for smile.py: set_temperature().

        Determine the location-set_temperature uri - from LOCATIONS.
        """
        locator = f'./location[@id="{loc_id}"]/actuator_functionalities/thermostat_functionality'
        thermostat_functionality_id = self._domain_objects.find(locator).get("id")

        return f"{LOCATIONS};id={loc_id}/thermostat;id={thermostat_functionality_id}"
