# %% IMPORTS
import asyncio
import functools
import random
import traceback
import socket
from collections import defaultdict
from typing import Any

import colorama

from BaseClasses import ItemClassification
from CommonClient import get_base_parser, gui_enabled, logger, server_loop
from NetUtils import ClientStatus, NetworkItem
from Utils import init_logging

from .container import CivVContainer
from .context import CivVContext
from .constants import ADDRESS, GAME_NAME, PORT
from .enums import CivVLocationType, CivVItemClassificationColors, CivVItemType, CivVNotificationTypes
from .exceptions import TunerConnectionException
from .items import ITEMS_DATA_BY_ID, CivVItemData
from .locations import LOCATIONS_DATA_BY_ID, LOCATIONS_DATA_BY_TYPE_ID
from .tuner import Tuner

# All declaration
__all__ = ["CivVClient"]


# %% CLIENT CLASS DEFINITION
class CivVClient:
    """
    Client class for Civ V AP.

    """

    def __init__(self, ctx: CivVContext):
        # Define instance attributes
        self.ctx: CivVContext = ctx
        "The Civ V context to use for this instance of AP"
        self.tuner: Tuner = Tuner()
        "Tuner instance to use for communicating with the game"

        # Define state variables
        self._game_is_ready: bool = False
        "Bool indicating whether game is currently ready"
        self._mod_is_ready: bool = False
        "Bool indicating whether AP mod is currently ready"

    @property
    def game_is_ready(self) -> bool:
        """
        Bool indicating whether game is currently ready

        """

        return self._game_is_ready

    @game_is_ready.setter
    def game_is_ready(self, ready: bool):
        # If the game is ready and was not ready before, store and send this to the client's console
        if ready and not self.game_is_ready:
            logger.info("Civ V is running")
            self._game_is_ready = True

        # If the game is not ready, store and send this to the client's console
        elif not ready:
            logger.info("Waiting for Civ V to start...")
            self._game_is_ready = False

    @property
    def mod_is_ready(self) -> bool:
        """
        Bool indicating whether AP mod is currently ready

        """

        return self._mod_is_ready

    async def set_mod_is_ready(self, _id: str | None):
        # If the mod is ready and was not ready before, store and send this to the client's console
        if _id == self.ctx.slot_data.output_file_id:
            if not self.mod_is_ready:
                self.ctx.received_item_ids = await self.tuner.get_item_table()
                self._mod_is_ready = True
                logger.info("Civ V AP Mod is connected and ready")
                await self.tuner.send_notification(
                    "Connected to AP",
                    "AP Mod was successfully connected to the AP Client.",
                    CivVNotificationTypes.generic
                )

        # If the mod is not ready (no ID received), store and send this to the client's console
        elif _id is None:
            self._mod_is_ready = False
            logger.info("Waiting for Civ V AP Mod to be ready...")

        # If the mod is ready, but its ID does not match the ID in the context, store and send this to the console
        elif _id != self.ctx.slot_data.output_file_id:
            self._mod_is_ready = False
            logger.info("Loaded Civ V AP Mod does not match the ID of the connected slot")
            await self.tuner.send_notification(
                "Cannot connect to AP",
                "Loaded AP Mod does not match the ID of the slot in the AP Client. Please use the correct version.",
                CivVNotificationTypes.negative
            )


    @staticmethod
    def update_func(func):
        """
        Simple decorator that marks the given `func` as an update cycle function.

        """

        function_name: str = func.__name__

        @functools.wraps(func)
        async def wrapper(*args, **kwargs):
            logger.debug(f"Executing: {function_name}")
            result = await func(*args, **kwargs)
            logger.debug(f"Finished: {function_name}")
            return result

        return wrapper

    @staticmethod
    def create_received_item_message(item: CivVItemData, player_name: str) -> str:
        """
        Creates a message to be shown in Civ V as an alert, indicating that given `item` was received from the provided
        `player_name`.

        """

        color = CivVItemClassificationColors.get_color(item.classification)
        return f"Received [{color}]{item.name}[ENDCOLOR] from [COLOR_POSITIVE_TEXT]{player_name}[ENDCOLOR]"

    def create_sent_item_message(self, item: NetworkItem, player_id: int) -> str:
        """
        Creates a message to be shown in Civ V as an alert, indicating that given `item` was sent to the provided
        `player_id`.

        """

        color = CivVItemClassificationColors.get_color(ItemClassification(item.flags))
        item_name = self.ctx.item_names.lookup_in_slot(item.item, player_id)
        player_name = self.ctx.player_names[player_id]
        return f"Sent [{color}]{item_name}[ENDCOLOR] to [COLOR_POSITIVE_TEXT]{player_name}[ENDCOLOR]"

    @classmethod
    def run_client(cls, server_address: str | None = None, password: str | None = None, name: str | None = None):
        """
        Creates a new instance of this client with associated context, and runs it.

        Automatically cleans up used resources once the client exits.

        """

        # Log that we are setting up the client
        init_logging(f"{GAME_NAME} Client")

        # Define async function to execute in a coroutine
        async def _main(_server_address: str | None, _password: str | None, _name: str | None):
            """
            Runs the client asynchronously in a spawn task until it exits.

            """

            # Retrieve the Civ V AP output file from the client's arguments, if it was given
            parser = get_base_parser()
            parser.add_argument("output_file", default=None, type=str, nargs="?", help="Path to Civ V AP output file")
            output_file: str | None = parser.parse_args().output_file
            if output_file is not None:
                _server_address, _name = CivVContainer.read_output_file(output_file)

            # Create context and add it as a task to the AP server loop
            ctx = CivVContext(_server_address, _password)
            ctx.auth = _name
            ctx.server_task = asyncio.create_task(server_loop(ctx), name="ServerLoop")

            # Run the GUI for the client if GUIs are enabled
            if gui_enabled:
                ctx.run_gui()
            await asyncio.sleep(1)

            # Create client and add it as a task
            ctx.client_task = asyncio.create_task(cls(ctx).run(), name="CivVClient")

            # Wait until the context has given the exit signal
            await ctx.exit_event.wait()

            # Wait until the context has shut down completely
            ctx.server_address = None
            await ctx.shutdown()

            # Wait until the client has also shut down completely
            if ctx.client_task:
                await asyncio.sleep(3)
                await ctx.client_task

        # Execute the coroutine
        colorama.init()
        asyncio.run(_main(server_address, password, name))
        colorama.deinit()

    async def run(self) -> None:
        """
        Runs this client until an exit signal is received from the context.

        """

        # Run this client indefinitely
        while True:
            # If the context has given the exit signal, exit the loop
            if self.ctx.exit_event.is_set():
                break

            # If the context has not provided us with a slot yet, try again later
            if not self.ctx.slot:
                await asyncio.sleep(3)
                continue

            # Set death link status for this player
            await self.ctx.update_death_link(self.ctx.slot_data.death_link)

            # Try to set up a socket connection for the Tuner
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                await asyncio.get_event_loop().sock_connect(sock, (ADDRESS, PORT))

            # If the connection cannot be set up, try again later. This also means that the game is not ready
            except ConnectionRefusedError:
                self.game_is_ready = False
                await asyncio.sleep(3)
                continue

            # Make sure the socket is not blocking and set it on the Tuner
            sock.setblocking(False)
            self.tuner.sock = sock

            # Start running the game update loop
            await self.run_update_loop()

            # If the game update loop ended, properly close the socket such that we can set it up again in the outer
            # loop
            sock.close()

    async def run_update_loop(self) -> None:
        """
        Runs the loop required for keeping Civ V updated with changes in the multiworld.

        This loop ends when either an exit signal is received from the context or when the connection to the game is
        lost.

        """

        # Perform game updates while a proper connection has been established
        while not self.ctx.exit_event.is_set():
            # Try to perform a game update cycle
            try:
                # If the client has lost connection to the slot, try again later
                if not self.ctx.slot:
                    continue

                # If the game is currently not ready to receive any commands, try again later
                if not self.game_is_ready and not await self.check_game_ready():
                    continue

                # If the AP mod is ready, perform a game update cycle
                if await self.check_mod_ready():
                    await self.perform_update_cycle()

                # If the AP mod was not ready, Make sure the game itself still is
                else:
                    _ = await self.check_game_ready()
                    await asyncio.sleep(4)

            # If we lost connection to the game at any point, break out of the game update loop to set it up again
            except TunerConnectionException as e:
                logger.debug(str(e))
                break

            # If any other exception occurred, we simply log the entire traceback and keep going
            except Exception:
                logger.debug(traceback.format_exc())

            # Wait a bit before performing the next update cycle
            finally:
                await asyncio.sleep(1)

    async def check_game_ready(self) -> bool:
        """
        Checks whether the game is currently ready and returns the result.

        """

        # Send ready check to the game and return the result
        self.game_is_ready = await self.tuner.send_ready_check()
        return self.game_is_ready

    async def check_mod_ready(self) -> bool:
        """
        Checks whether the AP mod is currently loaded and ready, and returns the result.

        """

        # Send mod ready check to the game and return the result
        await self.set_mod_is_ready(await self.tuner.is_mod_ready())
        return self.mod_is_ready

    async def perform_update_cycle(self) -> None:
        """
        Performs a game update cycle.

        """

        # If a connection to the server is currently established, perform an update cycle
        if self.ctx.server:
            # Process checked locations and received items
            await self.process_push_table()
            await self.process_sent_items()
            await self.process_death_links()
            await self.process_received_items()

    @update_func
    async def process_push_table(self) -> None:
        """
        Processes requests pushed by the APMod to the client and acts upon them.

        """

        # Retrieve the push table and process its contents
        push_table = await self.tuner.get_push_table()
        for key, value in push_table.items():
            match key:
                # If a full game sync was requested, perform it
                case "sync":
                    await self._perform_sync(push_table)

                # If victory was achieved
                case "victory":
                    # Send message that player has goaled their game
                    await self.ctx.send_msgs([{"cmd": "StatusUpdate", "status": ClientStatus.CLIENT_GOAL}])
                    self.ctx.has_achieved_victory = True

                # If a death link was triggered, send if death links can currently be sent
                case "death":
                    if self.ctx.can_send_death_link:
                        await self.ctx.send_death(f"{self.ctx.auth}{value}")

                # All other cases are location types
                case _:
                    # Send the locations of this location type that have not been sent yet
                    locations_to_send = set(value).difference(self.ctx.sent_locations[key])
                    await self.ctx.send_msgs(
                        [{"cmd": "LocationChecks",
                          "locations": [LOCATIONS_DATA_BY_TYPE_ID[(key, x)].ap_id for x in locations_to_send]},
                         ]
                    )
                    self.ctx.sent_locations[key].update(locations_to_send)

        # Make player able to send death links again
        self.ctx.can_send_death_link = True

    async def _perform_sync(self, location_table: dict[str, Any]) -> None:
        """
        Performs a full sync between the game and the multiworld.

        This involves granting all items again that have been sent from the multiworld to the player; and marking all
        locations that have been checked already that are not in the given `location_table`.

        """

        # Mark all checked locations for the player
        locations_to_mark: dict[CivVLocationType, list[int]] = {x: [] for x in CivVLocationType}
        for location_id_to_mark in self.ctx.checked_locations:
            # Retrieve the corresponding location and store the ID if it is not already in the location_table
            location = LOCATIONS_DATA_BY_ID[location_id_to_mark]
            if location.game_id not in location_table[location.type]:
                locations_to_mark[location.type].append(location.game_id)

        # Mark everything at once, as it is far more efficient
        # Also make sure to store that those locations have been sent to the multiworld now
        if policies_to_send := locations_to_mark[CivVLocationType.policy]:
            await self.tuner.grant_policies(policies_to_send)
            self.ctx.sent_locations[CivVLocationType.policy].clear()
            self.ctx.sent_locations[CivVLocationType.policy].update(policies_to_send)
        if policy_branches_to_unlock := locations_to_mark[CivVLocationType.policy_branch]:
            await self.tuner.unlock_policy_branches(policy_branches_to_unlock)
            self.ctx.sent_locations[CivVLocationType.policy_branch].clear()
            self.ctx.sent_locations[CivVLocationType.policy_branch].update(policy_branches_to_unlock)
        if techs_to_send := locations_to_mark[CivVLocationType.tech]:
            await self.tuner.grant_techs(techs_to_send)
            self.ctx.sent_locations[CivVLocationType.tech].clear()
            self.ctx.sent_locations[CivVLocationType.tech].update(techs_to_send)

        # Update the locations table for all locations to mark. The final one needs to be marked as finishing
        items = [(x, y) for x, y in locations_to_mark.items() if y]
        if items:
            for location_type, game_ids in items[:-1]:
                await self.tuner.update_location_table(location_type, game_ids)
            await self.tuner.update_location_table(*items[-1], is_finished=True)

        # Set received_items to the item table in the game
        self.ctx.received_item_ids = await self.tuner.get_item_table()

    @update_func
    async def process_sent_items(self) -> None:
        """
        Processes any queued sent item messages coming from the multiworld and sends them to Civ V.

        """

        # Process all queued sent item messages
        messages = []
        while self.ctx.queued_sent_items:
            messages.append(self.create_sent_item_message(*self.ctx.queued_sent_items.pop(0)))
        await self.tuner.send_alerts(messages)

    @update_func
    async def process_death_links(self) -> None:
        """
        Processes any queued death links received by the player from the multiworld and sends them to Civ V.

        """

        # Process all queued death links. If at least one death link was received, prevent death links from sending
        # until after the next time the push table is processed
        while self.ctx.queued_death_links:
            self.ctx.can_send_death_link = False
            effect = self.ctx.death_link_effect_list[random.randint(0, self.ctx.n_death_links_effects-1)]
            await self.tuner.send_death_link(effect.type, effect.amount, self.ctx.queued_death_links.pop(0))

    @update_func
    async def process_received_items(self) -> None:
        """
        Processes items that have been received by the player from the multiworld and grants them to the player.

        """

        # Grant all items that have not been received by the player yet
        filler_to_send = defaultdict(int)
        policies_to_send = []
        promotions_to_send = []
        techs_to_send = []
        settlers_to_send = 0
        items_to_receive = self.ctx.items_received[len(self.ctx.received_item_ids):]
        messages = []
        item_ids = []
        for network_item in items_to_receive:
            # Retrieve the data on this item and store both the item ID and player who had it for later
            item = ITEMS_DATA_BY_ID[network_item.item]
            item_ids.append(network_item.item)
            messages.append(self.create_received_item_message(item, self.ctx.player_names[network_item.player]))

            # Retrieve the ID to send to the player according to its item type
            match item.type:
                case CivVItemType.era | CivVItemType.tech:
                    techs_to_send.append(item.game_ids[self.ctx.received_item_ids.count(network_item.item)])
                case CivVItemType.policy:
                    policies_to_send.append(item.game_ids[self.ctx.received_item_ids.count(network_item.item)])
                case CivVItemType.promotion:
                    promotions_to_send.append(item.game_ids[self.ctx.received_item_ids.count(network_item.item)])
                case CivVItemType.settler:
                    settlers_to_send += 1
                case CivVItemType.bonus | CivVItemType.trap:
                    for name, value in item.action.items():
                        filler_to_send[name] += value

            # Add ID to list of received IDs to account for multiple progressive items being sent at once
            self.ctx.received_item_ids.append(network_item.item)

        # Grant all policies; promotions; and techs at once, as it is far more efficient
        if policies_to_send:
            await self.tuner.grant_policies(policies_to_send)
        if promotions_to_send:
            await self.tuner.grant_promotions(promotions_to_send)
        if techs_to_send:
            await self.tuner.grant_techs(techs_to_send)

        # Grant all settlers
        if settlers_to_send:
            await self.tuner.grant_settlers(settlers_to_send)

        # Send all filler items
        for name, value in filler_to_send.items():
            await getattr(self.tuner, name)(value)

        # Finally, send an alert to the player for each item sent and update the item table
        if items_to_receive:
            await self.tuner.send_alerts(messages)
            await self.tuner.update_item_table(item_ids)
