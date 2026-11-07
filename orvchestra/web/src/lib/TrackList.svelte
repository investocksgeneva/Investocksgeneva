<script>
  import { onMount } from "svelte";
  import { player, playQueue, addToQueue } from "./player.svelte.js";
  import { api } from "./api.js";

  let { tracks, showArt = false, showAlbum = false } = $props();

  let manualPlaylists = $state([]);
  let pickerOpenFor = $state(null);
  let addedFeedback = $state(null);

  onMount(async () => {
    try {
      const all = await api.playlists();
      manualPlaylists = all.filter((p) => !p.is_smart);
    } catch {
      // Playlist picker just won't offer anything -- not worth surfacing
      // a banner error for a feature the user hasn't opened yet.
    }
  });

  function play(index) {
    playQueue(
      tracks.map((t) => t.id),
      index,
    );
  }

  function queueTrack(trackId) {
    addToQueue([trackId]);
  }

  function togglePicker(trackId) {
    pickerOpenFor = pickerOpenFor === trackId ? null : trackId;
  }

  async function addToPlaylist(playlistId, playlistName, trackId) {
    pickerOpenFor = null;
    await api.addPlaylistItems(playlistId, [trackId]);
    addedFeedback = `Added to "${playlistName}"`;
    setTimeout(() => {
      if (addedFeedback === `Added to "${playlistName}"`) addedFeedback = null;
    }, 2000);
  }
</script>

<div class="row-list">
  {#each tracks as track, index (track.id)}
    <div class="row-item-wrap" class:active={player.currentTrack?.id === track.id}>
      <button class="row-item" onclick={() => play(index)}>
        {#if showArt}
          {#if track.art_url_small}
            <img class="row-art" src={track.art_url_small} alt="" loading="lazy" />
          {:else}
            <div class="row-art art-placeholder"></div>
          {/if}
        {:else}
          <span class="row-index">{track.track_number ?? index + 1}</span>
        {/if}
        <div class="row-text">
          <div class="row-title">{track.title}</div>
          <div class="row-subtitle">
            {track.artist ?? track.album_artist ?? ""}{showAlbum && track.album ? ` — ${track.album}` : ""}
          </div>
        </div>
        {#if !track.online}
          <span class="badge" style="background: var(--danger)">Offline</span>
        {/if}
      </button>
      <div class="playlist-picker">
        <button
          class="row-add-playlist"
          aria-label={`Add "${track.title}" to a playlist`}
          onclick={() => togglePicker(track.id)}
        >
          ♪+
        </button>
        {#if pickerOpenFor === track.id}
          <div class="playlist-picker-menu">
            {#if manualPlaylists.length === 0}
              <p class="empty-state">No playlists yet — create one on the Playlists page.</p>
            {:else}
              {#each manualPlaylists as playlist (playlist.id)}
                <button onclick={() => addToPlaylist(playlist.id, playlist.name, track.id)}>
                  {playlist.name}
                </button>
              {/each}
            {/if}
          </div>
        {/if}
      </div>
      <button
        class="row-add-queue"
        aria-label={`Add "${track.title}" to queue`}
        onclick={() => queueTrack(track.id)}
      >
        +
      </button>
    </div>
  {/each}
</div>
{#if addedFeedback}
  <p class="empty-state" style="position: fixed; bottom: 90px; left: 0; right: 0; text-align: center; pointer-events: none">
    {addedFeedback}
  </p>
{/if}
