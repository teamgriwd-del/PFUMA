"""Zimbabwe's districts and their provinces: the one reference list. Not demo data.

Checked 2026-12-28 against three public sources:
- ZIMSTAT, 2022 Population and Housing Census, preliminary report: district tables.
- OCHA / HDX common dataset "Zimbabwe - Subnational Administrative Boundaries" (source ZIMSTAT,
  reviewed 2025-01-28): names, provinces and the codes below. Licence CC BY-IGO.
- Veterinary Services presentation on the Commercial Farmers' Union site (disease614.pdf): 60 district
  offices. It gives the number, not the names, so DVS still has to confirm its own list.

ZIMSTAT counts 91 census districts because it splits towns from the rural district around them:
60 in DISTRICTS, 4 in CITIES and 27 in TOWNS. Road checks compare all 91, so Mutare Urban and
Mutare Rural are two places.

Which DVS office covers a place is a separate question. DISTRICTS is also our DVS office list,
because it matches the count of 60. No office is given for a city or a town until DVS says who covers it.
"""

DISTRICTS = {      # province: {district: code}
    'Manicaland': {'Buhera': 'ZWE.002.001', 'Chimanimani': 'ZWE.002.002', 'Chipinge': 'ZWE.002.003', 'Makoni': 'ZWE.002.004',
                   'Mutare': 'ZWE.002.005', 'Mutasa': 'ZWE.002.006', 'Nyanga': 'ZWE.002.007'},
    'Mashonaland Central': {'Bindura': 'ZWE.003.001', 'Muzarabani': 'ZWE.003.002', 'Guruve': 'ZWE.003.003', 'Mazowe': 'ZWE.003.004',
                            'Mount Darwin': 'ZWE.003.005', 'Rushinga': 'ZWE.003.006', 'Shamva': 'ZWE.003.007', 'Mbire': 'ZWE.003.008'},
    'Mashonaland East': {'Chikomba': 'ZWE.004.001', 'Goromonzi': 'ZWE.004.002', 'Hwedza': 'ZWE.004.003', 'Marondera': 'ZWE.004.004',
                         'Mudzi': 'ZWE.004.005', 'Murehwa': 'ZWE.004.006', 'Mutoko': 'ZWE.004.007', 'Seke': 'ZWE.004.008',
                         'Uzumba-Maramba-Pfungwe': 'ZWE.004.009'},
    'Mashonaland West': {'Chegutu': 'ZWE.005.001', 'Hurungwe': 'ZWE.005.002', 'Kariba': 'ZWE.005.004', 'Makonde': 'ZWE.005.005',
                         'Zvimba': 'ZWE.005.006', 'Mhondoro-Ngezi': 'ZWE.005.012', 'Sanyati': 'ZWE.005.013'},
    'Matabeleland North': {'Binga': 'ZWE.006.001', 'Bubi': 'ZWE.006.002', 'Hwange': 'ZWE.006.003', 'Lupane': 'ZWE.006.004',
                           'Nkayi': 'ZWE.006.005', 'Tsholotsho': 'ZWE.006.006', 'Umguza': 'ZWE.006.007'},
    'Matabeleland South': {'Beitbridge': 'ZWE.007.001', 'Bulilima': 'ZWE.007.002', 'Mangwe': 'ZWE.007.003', 'Gwanda': 'ZWE.007.004',
                           'Insiza': 'ZWE.007.005', 'Matobo': 'ZWE.007.006', 'Umzingwane': 'ZWE.007.007'},
    'Midlands': {'Chirumhanzu': 'ZWE.008.001', 'Gokwe North': 'ZWE.008.002', 'Gokwe South': 'ZWE.008.003', 'Gweru': 'ZWE.008.004',
                 'Kwekwe': 'ZWE.008.005', 'Mberengwa': 'ZWE.008.006', 'Shurugwi': 'ZWE.008.007', 'Zvishavane': 'ZWE.008.008'},
    'Masvingo': {'Bikita': 'ZWE.009.001', 'Chiredzi': 'ZWE.009.002', 'Chivi': 'ZWE.009.003', 'Gutu': 'ZWE.009.004',
                 'Masvingo': 'ZWE.009.005', 'Mwenezi': 'ZWE.009.006', 'Zaka': 'ZWE.009.007'},
}
CITIES = {
    'Bulawayo': {'Bulawayo': 'ZWE.001.001'},
    'Harare': {'Harare': 'ZWE.010.001', 'Chitungwiza': 'ZWE.010.002', 'Epworth': 'ZWE.010.003'},
}
TOWNS = {
    'Manicaland': {'Mutare Urban': 'ZWE.002.008', 'Rusape': 'ZWE.002.009', 'Chipinge Urban': 'ZWE.002.010'},
    'Mashonaland Central': {'Mvurwi': 'ZWE.003.009', 'Bindura Urban': 'ZWE.003.010'},
    'Mashonaland East': {'Marondera Urban': 'ZWE.004.010', 'Ruwa': 'ZWE.004.011'},
    'Mashonaland West': {'Kadoma Urban': 'ZWE.005.003', 'Chinhoyi': 'ZWE.005.007', 'Chegutu Urban': 'ZWE.005.008', 'Kariba Urban': 'ZWE.005.009',
                         'Norton': 'ZWE.005.010', 'Karoi': 'ZWE.005.011'},
    'Matabeleland North': {'Hwange Urban': 'ZWE.006.008', 'Victoria Falls': 'ZWE.006.009'},
    'Matabeleland South': {'Gwanda Urban': 'ZWE.007.008', 'Beitbridge Urban': 'ZWE.007.009', 'Plumtree': 'ZWE.007.010'},
    'Midlands': {'Gweru Urban': 'ZWE.008.009', 'Kwekwe Urban': 'ZWE.008.010', 'Redcliff': 'ZWE.008.011', 'Zvishavane Urban': 'ZWE.008.012',
                 'Shurugwi Urban': 'ZWE.008.013', 'Gokwe South Urban': 'ZWE.008.014'},      # OCHA writes 'Shurugwi Town'
    'Masvingo': {'Masvingo Urban': 'ZWE.009.008', 'Chiredzi Urban': 'ZWE.009.009'},
    'Harare': {'Harare Rural': 'ZWE.010.004'},      # the one place here that isn't a town
}
ALSO = {'Centenary': 'Muzarabani', 'Wedza': 'Hwedza', 'UMP': 'Uzumba-Maramba-Pfungwe'}      # other names for the same district
