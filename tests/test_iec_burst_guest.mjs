// SPDX-License-Identifier: BSD-2-Clause
// Deterministic electrical fixture for the actual X16 research addon.
// This test is NOT an ESP32 firmware or a full C128 burst protocol test.
import fs from 'node:fs';
import { createRequire } from 'node:module';
import { resolve, join } from 'node:path';
import { tmpdir } from 'node:os';
import assert from 'node:assert/strict';

const [addonPath,rom,mhzString] = process.argv.slice(2);
const mhz = Number(mhzString);
assert([2,8].includes(mhz));
const dir=fs.mkdtempSync(join(tmpdir(),'x16-burst-guest-'));
const bas=join(dir,'burst.bas');
const tx=0xa5, rx=0x69;
fs.writeFileSync(bas,
    '10 POKE 40704,0:POKE 40706,56\n' +
    '20 POKE 40715,20:POKE 40712,'+(5*mhz-2)+':POKE 40714,'+tx+'\n' +
    '30 IF (PEEK(40717) AND 4)=0 THEN 30\n' +
    '40 POKE 40715,12:POKE 40714,0\n' +
    '50 POKE 40704,16\n' +
    '60 IF (PEEK(40717) AND 4)=0 THEN 60\n' +
    '70 X=PEEK(40714):PRINT "BURST RX:";X\n' +
    '80 IF X='+rx+' THEN PRINT "BURST-";"DONE"\n' +
    '90 POKE 40704,0:POKE 40715,0:END\nRUN\n');
let now=0, old=15, txEdges=[], incoming=[], began=false, index=0, exchanges=0, fwData=1;
function exchange(ns, levels) {
    now+=ns;
    ++exchanges;
    if ((old^levels)&8) txEdges.push({time:now, high:!!(levels&8), data:levels&1});
    // The guest lowers ordinary CLK after arming external shift input.
    if (!began && txEdges.length===16 && !(levels&2)) {
        began=true;
        for(let b=0;b<8;++b) {
            const data=(rx>>(7-b))&1;
            incoming.push({time:now+20000+b*10000,high:0,data},
                          {time:now+25000+b*10000,high:1,data});
        }
    }
    let n=0, packed=0;
    while(index<incoming.length && incoming[index].time<=now) {
        const edge=incoming[index++];
        fwData=edge.data;
        packed|=(edge.high|edge.data*2)<<(2*n++);
    }
    old=levels;
    return (2|fwData)+4*n+64*packed;
}

try {
    const addon=createRequire(import.meta.url)(resolve(addonPath));
    addon.start(['x16emu','-rom',resolve(rom),'-mhz',mhzString,'-nohostfs','-research-firmware-iec',
        '-iec-srq','-research-iec-burst','-warp','-echo','raw','-sound','none','-bas',bas],
        exchange,'BURST-DONE',false,Buffer.alloc(0));
    let slices=0;
    while (addon.slice(16384)) {
        if(++slices>10000) throw Error('Guest did not finish');
    }
    assert.equal(addon.close(),0);
    assert.equal(txEdges.length,16);
    let word=0;
    txEdges.forEach((edge,i)=>{
        assert.equal(edge.high,!!(i%2));
        if(i) assert.equal(edge.time-txEdges[i-1].time,5000);
        if(edge.high) word=(word<<1)|edge.data;
    });
    assert.equal(word,tx);
    assert.equal(index,16);
    console.error(`Guest ${mhz} MHz: exact 5us half-period, TX=0x${word.toString(16)}, all 16 RX edges supplied; ${exchanges} exchanges`);
} finally { fs.rmSync(dir,{recursive:true,force:true}); }
