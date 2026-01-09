import pandas as pd

def duration_to_minutes(duration):
    
    hours = 0
    minutes = 0
    if 'H' in duration:
        hours = int(duration.split('H')[0].replace('PT',''))
        if 'M' in duration:
            minutes = int(duration.split('H')[1].replace('M',''))
    elif 'M' in duration:
        minutes = int(duration.replace('PT','').replace('M',''))
    return hours * 60 + minutes

def select_best_flight(df):
    
    df = df.copy()
    
    
    df['duration_min'] = df['duration'].apply(duration_to_minutes)
    
   
    df['date'] = pd.to_datetime(df['date'])
    df['day_of_week'] = df['date'].dt.dayofweek  # 0=Mon, 6=Sun
    df['is_weekend'] = df['day_of_week'].apply(lambda x: 1 if x >= 5 else 0)
    
    
    df['price_norm'] = (df['price'] - df['price'].min()) / (df['price'].max() - df['price'].min() + 1e-6)
    df['duration_norm'] = (df['duration_min'] - df['duration_min'].min()) / (df['duration_min'].max() - df['duration_min'].min() + 1e-6)
    
    
    df['stops_penalty'] = df['stops'] * 0.1
    
    
    df['weekend_penalty'] = df['is_weekend'] * 0.05
    
    
    df['score'] = 0.5 * df['price_norm'] + 0.3 * df['duration_norm'] + df['stops_penalty'] + df['weekend_penalty']
    
    
    best = df.loc[df['score'].idxmin()].to_dict()
    
    
    reason = f"Lowest score based on price ({best['price']} INR), duration ({best['duration_min']} min) and stops ({best['stops']})"
    
    return {
        "best_date": str(best['date'].date()),
        "best_price": best['price'],
        "airline": best['airline'],
        "flight_number": best.get('flight_number'),
        "stops": best['stops'],
        "duration": best.get('duration'),
        "duration_min": best.get('duration_min'),
        "reason": reason
    }
