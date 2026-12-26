<template>
  <svg viewBox="0 0 376 132" fill="none" aria-hidden="true" class="campus">
    <defs>
      <linearGradient id="sky" x1="0" y1="0" x2="0" y2="1" gradientUnits="objectBoundingBox">
        <stop stop-color="#dcf4ec" />
        <stop offset="1" stop-color="#effaf4" stop-opacity=".2" />
      </linearGradient>
      <linearGradient id="grass">
        <stop stop-color="#e7f5ef" stop-opacity="0" />
        <stop offset=".5" stop-color="#b4dfcf" />
        <stop offset="1" stop-color="#e7f5ef" stop-opacity="0" />
      </linearGradient>
      <g id="pine" stroke-linejoin="round" stroke-width="1.35">
        <path
          d="M0 0 Q-20 -7 -13 -22 Q-11 -27 -11 -31 Q-10 -43 0 -49 Q10 -46 10 -34 Q18 -29 14 -18 Q20 -5 0 0Z"
          fill="currentColor"
          stroke="#569689"
        />
        <path d="M0 11V-34M0 -9l-7 -8M0 -17l6 -8" stroke="#427f72" />
      </g>
      <g id="win" stroke="#578e84" stroke-width="1.1">
        <path d="M0 0v-10a4 4 0 0 1 8 0V0Z" fill="#add9cf" />
        <path d="M4 -14V0" />
      </g>
    </defs>
    <ellipse cx="188" cy="119" rx="187" ry="8" fill="url(#grass)" />
    <path
      d="M39 112Q28 87 57 81Q57 57 83 59Q87 30 122 36Q149 -3 199 21Q247 11 266 54Q306 31 312 75Q349 76 339 112"
      fill="url(#sky)"
    />
    <circle cx="238" cy="38" r="21" fill="#ffe3a5" />
    <g stroke="#91c1b2" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round">
      <path
        d="M44 63h34m-28 0q0-6 8-5 1-11 13-10 8 0 9 9h10M263 66h40q-1-6-9-6-3-10-13-8-6 0-8 7m-24 7h8"
      />
      <path
        d="M39 104q-3-10 13-13 5-16 24-8 12-26 32-7 16-16 27-5h112q22-15 29 5 18-10 28 8 25-3 24 17"
        fill="#d2ebdf"
        stroke="none"
      />
    </g>
    <g stroke="#397d71" stroke-width="1.5" stroke-linejoin="round">
      <path d="M95 115V80H281V115" fill="#ebf6ee" />
      <path d="M90 81l10-9h176l10 9Z" fill="#65a897" />
      <path d="M95 84h186M96 106h185" />
      <path d="M135 113V72h106v41" fill="#fbfdf8" />
      <path d="M164 58V46c0-9 14-17 24-17s24 8 24 17v12" fill="#91cabb" />
      <path d="M177 53q-3-13 11-24 12 11 11 24m-38-6h54M188 30V11M188 12q10-4 18 1v10q-9-4-18-1" />
      <path d="M189 12q10-4 17 1v9q-10-4-17-1" fill="#e4b760" stroke-width=".8" />
      <path d="M128 73l60-26 60 26Z" fill="#79b5a5" />
      <path d="M141 72l47-20 47 20Z" fill="#fcfbef" />
      <circle cx="188" cy="63" r="5.4" fill="white" />
      <path d="M188 59v4l3 1" stroke-width="1.2" />
      <path d="M129 73h118v5H129zM132 111h112v4H132zM127 115h122v4H127z" fill="#d5eae0" />
      <path d="M175 111V95a13 13 0 0 1 26 0v16" fill="#6aa899" />
      <path d="M188 83v28m-12-16h24" />
      <path
        v-for="x in [141, 159, 211, 229]"
        :key="x"
        :d="`M${x} 78h6v33h-6zm-2 3h10m-10 27h10`"
        fill="#cee8dd"
      />
      <use v-for="x in [103, 118, 250, 265]" :key="x" href="#win" :x="x" y="102" />
    </g>
    <g stroke-linecap="round">
      <use href="#pine" transform="translate(87 106) scale(.93)" color="#aadac5" />
      <use href="#pine" transform="translate(64 109) scale(.67)" color="#d4ebcc" />
      <use href="#pine" transform="translate(290 105) scale(1.02)" color="#afdbcd" />
      <use href="#pine" transform="translate(314 109) scale(.62)" color="#d7edcf" />
      <path d="M26 117h89m145 0h84M13 117h4m341 0h-4" stroke="#71a597" stroke-width="1.6" />
      <path
        d="M27 86q2-13-10-10-10 6 9 8 10 1 14-20Q45 34 98 38"
        stroke="#72ad9d"
        stroke-width="1.5"
        stroke-dasharray="3 5"
      />
      <g stroke="#267869" stroke-linejoin="round" stroke-width="1.45">
        <path d="M93 33l44-18-16 33-10-10-6 7v-9Z" fill="#fff" />
        <path d="M105 36l32-21-26 23-6 7Z" fill="#85c5b4" />
        <path d="M111 38l26-23-16 33Z" fill="#c4e7df" />
      </g>
      <path d="M305 30q5-2 8 3 3-6 8-6m-37 9q4-1 6 3 2-4 6-4" stroke="#689d90" stroke-width="1.5" />
      <path d="M143 38h8m-4-4v8m187 29h8m-4-4v8M67 20h8m-4-4v8" stroke="#dda54d" stroke-width="1.7" />
    </g>
  </svg>
</template>
